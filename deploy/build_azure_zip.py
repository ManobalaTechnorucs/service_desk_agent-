"""Build a clean, secret-free ZIP archive for Azure App Service Manual Zip Deployment."""

from __future__ import annotations

import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
OUT_ZIP = PROJECT_ROOT / "deploy" / "azure-webapp-deploy.zip"

INCLUDE_ROOT_FILES = {
    "__init__.py",
    "config.py",
    "main.py",
    "requirements.txt",
}

INCLUDE_DIRS = [
    "agents",
    "api_clients",
    "database",
    "knowledge_base",
    "observability",
    "prompts",
    "rag",
    "schemas",
    "scripts",
    "security",
    "services",
    "teams",
    "tools",
    "frontend/dist",
    "data/chroma_db",
]


def build_zip() -> Path:
    OUT_ZIP.parent.mkdir(parents=True, exist_ok=True)
    if OUT_ZIP.exists():
        OUT_ZIP.unlink()

    file_count = 0
    with zipfile.ZipFile(OUT_ZIP, "w", zipfile.ZIP_DEFLATED) as zf:
        for fname in sorted(INCLUDE_ROOT_FILES):
            fpath = PROJECT_ROOT / fname
            if fpath.is_file():
                zf.write(fpath, arcname=fname)
                file_count += 1

        for rel_dir in INCLUDE_DIRS:
            dir_path = PROJECT_ROOT / rel_dir
            if not dir_path.exists():
                continue
            for fpath in sorted(dir_path.rglob("*")):
                if not fpath.is_file():
                    continue
                if "__pycache__" in fpath.parts or fpath.suffix in {".pyc", ".pyo"}:
                    continue
                arcname = fpath.relative_to(PROJECT_ROOT).as_posix()
                zf.write(fpath, arcname=arcname)
                file_count += 1

    size_mb = round(OUT_ZIP.stat().st_size / (1024 * 1024), 2)
    print(f"Created {OUT_ZIP} ({file_count} files, {size_mb} MB)")
    return OUT_ZIP


if __name__ == "__main__":
    build_zip()
