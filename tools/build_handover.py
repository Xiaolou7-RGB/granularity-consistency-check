"""Prepare and seal an offline Windows/Docker handover without personal runtime files."""
import argparse
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import zipfile

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / 'deploy' / 'handover'


def checksum(path):
    value = sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def docker_image(tag):
    value = subprocess.check_output(['docker', 'image', 'inspect', tag], text=True)
    info = json.loads(value)[0]
    if info['Architecture'] != 'amd64' or info['Os'] != 'linux':
        raise ValueError('The delivery images must be linux/amd64')
    repository = tag.rsplit(':', 1)[0]
    return {'tag': tag, 'id': info['Id'],
            'repo_digests': [item for item in info.get('RepoDigests', []) if item.startswith(repository + '@')]}


def prepare(output):
    if output.exists():
        raise ValueError('Output already exists; choose a new directory to preserve it')
    output.mkdir(parents=True)
    revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    names = subprocess.check_output(['git', 'ls-files', '--cached', '--others', '--exclude-standard', '-z'], cwd=ROOT).decode().split('\0')
    for name in sorted(set(names) - {''}):
        path = ROOT / name
        if not path.is_file():
            raise ValueError(f'Tracked source file is missing: {name}')
        target = output / 'project' / name
        if not target.resolve().is_relative_to((output / 'project').resolve()):
            raise ValueError('Source path escapes the project')
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
    for directory in ('inputs', 'baseline', 'images', 'tools', 'validation'):
        (output / directory).mkdir()
    inputs = {}
    for role, name in [('report', '10月最小颗粒度报表（日清电量调整后）.xlsx'),
                       ('load', '负荷侧基础数据导出2026-10-01_2026-10-31.xlsx')]:
        source = ROOT.parent / name
        target = output / 'inputs' / name
        shutil.copy2(source, target)
        if checksum(source) != checksum(target):
            raise ValueError('Input copying failed')
        inputs[role] = {'path': target.relative_to(output).as_posix(), 'sha256': checksum(target), 'bytes': target.stat().st_size}
    for name in ('Common.ps1', 'Start.ps1', 'Stop.ps1', 'Verify.ps1'):
        # Windows PowerShell 5.1 recognizes UTF-8 script contents with a BOM.
        text = (TEMPLATES / name).read_text(encoding='utf-8')
        (output / 'tools' / name).write_text(text, encoding='utf-8-sig', newline='\r\n')
    for name in ('Start', 'Stop', 'Verify'):
        content = ('@echo off\r\npowershell.exe -NoProfile -ExecutionPolicy Bypass -File '
                   f'"%~dp0tools\\{name}.ps1" %*\r\n'
                   'if errorlevel 1 (\r\n  echo.\r\n  echo Failed. Read the message above.\r\n  pause\r\n  exit /b 1\r\n)\r\n'
                   'pause\r\n')
        (output / f'{name}.cmd').write_bytes(content.encode('ascii'))
    shutil.copy2(TEMPLATES / 'compose.yaml', output / 'compose.yaml')
    shutil.copy2(TEMPLATES / 'README_CN.md', output / 'README_CN.md')
    (output / '.dockerignore').write_text('*\n!project\n!project/**\nproject/.git\nproject/.env\nproject/.venv\nproject/.uv-cache\nproject/data\nproject/.artifacts\nproject/**/__pycache__\n', encoding='utf-8')
    delivery = {'format': 1, 'created_date': datetime.now().astimezone().isoformat(),
                'source_commit': revision, 'platform': 'Windows x64 + Docker Desktop Linux/amd64',
                'compose_project': 'granularity-handover-20261212',
                'month': '2026-10', 'conditions': {'annual_reference_price': '344.845', 'monthly_reference_price': '397.575'},
                'inputs': inputs, 'history_included': False,
                'images': {'app': {'tag': f'granularity-handoff-app:20261212-{revision[:7]}'},
                           'db': {'tag': 'granularity-handoff-mysql:20261212'}}}
    (output / 'delivery.json').write_text(json.dumps(delivery, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'prepared': str(output), 'source_files': len(set(names) - {''}), 'application_image': delivery['images']['app']['tag']}, ensure_ascii=True))


def seal(output):
    info = json.loads((output / 'delivery.json').read_text(encoding='utf-8'))
    for name in ('app', 'db'):
        info['images'][name] = docker_image(info['images'][name]['tag'])
    for name in ('.env', '.git', 'project/.env', 'project/.venv', 'project/data', 'project/.artifacts'):
        if (output / name).exists():
            raise ValueError(f'Personal runtime file must not enter the archive: {name}')
    if not (output / 'baseline' / 'local-reference.json').exists():
        raise ValueError('Source-computer reference has not been generated')
    if not (output / 'images' / 'runtime-images.tar').is_file():
        raise ValueError('Offline images are missing')
    (output / 'delivery.json').write_text(json.dumps(info, ensure_ascii=False, indent=2), encoding='utf-8')
    files = sorted(p for p in output.rglob('*') if p.is_file() and p.name != 'checksums.json')
    manifest = {'algorithm': 'sha256', 'files': [{'path': p.relative_to(output).as_posix(), 'bytes': p.stat().st_size, 'sha256': checksum(p)} for p in files]}
    (output / 'checksums.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    archive = output.with_suffix('.zip')
    if archive.exists():
        raise ValueError('Archive already exists; it will not be overwritten')
    with zipfile.ZipFile(archive, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=4, allowZip64=True) as zipped:
        for path in sorted(p for p in output.rglob('*') if p.is_file()):
            zipped.write(path, (Path(output.name) / path.relative_to(output)).as_posix())
    archive_hash = checksum(archive)
    archive.with_suffix('.zip.sha256').write_text(f'{archive_hash}  {archive.name}\n', encoding='ascii')
    print(json.dumps({'archive': str(archive), 'bytes': archive.stat().st_size, 'sha256': archive_hash, 'files': len(manifest['files']) + 1}, ensure_ascii=True), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--seal', action='store_true')
    args = parser.parse_args()
    output = args.output.resolve()
    if output == ROOT or output in ROOT.parents:
        raise ValueError('Output must be a dedicated directory')
    (seal if args.seal else prepare)(output)


if __name__ == '__main__':
    main()
