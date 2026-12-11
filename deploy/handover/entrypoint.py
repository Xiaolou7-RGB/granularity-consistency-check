"""Migrate this deployment's database before starting its single app worker."""
import os
import sys
from pathlib import Path

from alembic import command
from alembic.config import Config

os.chdir(Path(__file__).resolve().parents[2])
command.upgrade(Config('alembic.ini'), 'head')
os.execv(sys.executable, [sys.executable, '-m', 'uvicorn', 'app.main:app',
                         '--host', '0.0.0.0', '--port', '8000', '--workers', '1'])
