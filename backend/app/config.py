from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://app:app@localhost:5432/docassist"
    jwt_secret: str = "dev-secret-change-me-in-production-please"
    jwt_expire_minutes: int = 720
    llm_model: str = "gemini/gemini-3.8-flash"
    llm_api_key: str = ""
    llm_api_base: str = ""
    llm_timeout_seconds: int = 60
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dim: int = 384
    embedding_batch_size: int = 32
    embedder_backend: str = "auto"
    top_k: int = 8
    relevance_threshold: float = 0.55  # cosine similarity; calibrate with eval/run_eval.py --retrieval-only
    upload_dir: str = "/data/uploads"
    sample_pdfs_dir: str = "/data/sample_pdfs"
    ocr_lang: str = "eng"
    max_upload_mb: int = 50
    stale_job_minutes: int = 15
    run_embedded_worker: bool = False

    # Variant toggles (all 4 supported; C active by default)
    active_variant: str = "C"
    enable_variant_a: bool = True
    enable_variant_b: bool = True
    enable_variant_c: bool = True
    enable_variant_d: bool = True


settings = Settings()
