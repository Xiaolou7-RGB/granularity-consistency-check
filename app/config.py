from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, SecretStr

ROOT = Path(__file__).resolve().parents[1]

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / '.env', extra='ignore')
    shared_load: bool = True
    database_url: str = ''
    test_database_url: str = ''
    data_dir: Path = ROOT / 'data'
    ollama_url: str = 'http://127.0.0.1:11434'
    ollama_model: str = ''
    ai_provider: str = 'ollama'
    ai_timeout_seconds: float = 45
    deepseek_base_url: str = 'https://api.deepseek.com'
    deepseek_model: str = 'deepseek-flash'
    deepseek_api_key: SecretStr = Field(default=SecretStr(''), exclude=True, repr=False)

settings = Settings()
