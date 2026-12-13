"""Per-response scratch space, never shared with historical task directories."""
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.responses import FileResponse


class DerivedDownload(FileResponse):
    def __init__(self, path, scratch):
        self.scratch = scratch
        super().__init__(path, filename=path.name, headers={'Cache-Control':'no-store'},
                         media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

    async def __call__(self, scope, receive, send):
        # Avoid deferred pathsend: cleanup must follow the last file read.
        extensions = dict(scope.get('extensions', {}))
        extensions.pop('http.response.pathsend', None)
        try:
            await super().__call__({**scope, 'extensions':extensions}, receive, send)
        finally:
            self.scratch.cleanup()


def download(build):
    scratch = TemporaryDirectory(prefix='settlement-export-')
    try:
        return DerivedDownload(build(Path(scratch.name)), scratch)
    except BaseException:
        scratch.cleanup()
        raise
