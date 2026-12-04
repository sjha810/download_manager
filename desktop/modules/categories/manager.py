"""Automatic and user-defined download category management."""

from __future__ import annotations

from pathlib import Path

from config.constants import DEFAULT_CATEGORIES
from domain.entities import CategoryEntity
from infrastructure.database.repositories import CategoryRepository

_MIME_CATEGORY_MAP: dict[str, str] = {
    "application/pdf": "Documents",
    "application/msword": "Documents",
    "application/vnd.openxmlformats-officedocument": "Documents",
    "text/plain": "Documents",
    "text/csv": "Documents",
    "application/zip": "Archives",
    "application/x-7z-compressed": "Archives",
    "application/x-rar-compressed": "Archives",
    "application/gzip": "Archives",
    "application/x-tar": "Archives",
    "application/x-msdownload": "Software",
    "application/x-msi": "Software",
    "application/vnd.apple.mpegurl": "Videos",
    "application/x-mpegurl": "Videos",
}


class CategoryManager:
    """Resolves download categories by file extension or MIME type and ensures folders exist."""

    def __init__(self, repo: CategoryRepository, base_download_dir: Path) -> None:
        self._repo = repo
        self._base_dir = base_download_dir

    def set_base_dir(self, base_download_dir: Path) -> None:
        self._base_dir = base_download_dir

    def ensure_defaults(self) -> list[CategoryEntity]:
        """Seed built-in categories if missing and create destination folders."""
        existing = {c.name.lower(): c for c in self._repo.list_all()}
        result: list[CategoryEntity] = []
        for item in DEFAULT_CATEGORIES:
            name = str(item["name"])
            subfolder = str(item["subfolder"])
            extensions = [str(e).lower() for e in item["extensions"]]  # type: ignore[attr-defined]
            if name.lower() in existing:
                cat = existing[name.lower()]
                Path(cat.destination_path).mkdir(parents=True, exist_ok=True)
                result.append(cat)
            else:
                dest = self._base_dir / subfolder
                dest.mkdir(parents=True, exist_ok=True)
                created = self._repo.upsert(
                    CategoryEntity(
                        id=None,
                        name=name,
                        destination_path=str(dest),
                        extensions=extensions,
                    )
                )
                result.append(created)
        return result

    def list_categories(self) -> list[CategoryEntity]:
        return self._repo.list_all()

    def save_category(
        self,
        name: str,
        destination_path: Path,
        extensions: list[str],
    ) -> CategoryEntity:
        clean_exts = []
        for ext in extensions:
            norm = ext.strip().lower()
            if not norm:
                continue
            if not norm.startswith("."):
                norm = f".{norm}"
            clean_exts.append(norm)
        destination_path.mkdir(parents=True, exist_ok=True)
        return self._repo.upsert(
            CategoryEntity(
                id=None,
                name=name.strip(),
                destination_path=str(destination_path),
                extensions=sorted(set(clean_exts)),
            )
        )

    def delete_category(self, category_id: int) -> None:
        self._repo.delete(category_id)

    def detect_category(
        self,
        filename: str,
        mime_type: str | None = None,
        *,
        preferred_name: str | None = None,
    ) -> CategoryEntity:
        """Resolve matching category by explicit preference, extension, or MIME type."""
        categories = self._repo.list_all()
        if not categories:
            categories = self.ensure_defaults()

        by_name = {c.name.lower(): c for c in categories}
        if preferred_name and preferred_name.lower() in by_name:
            return by_name[preferred_name.lower()]

        ext = Path(filename).suffix.lower()
        if ext:
            for cat in categories:
                if ext in {e.lower() for e in cat.extensions}:
                    return cat

        if mime_type:
            clean_mime = mime_type.split(";", 1)[0].strip().lower()
            if clean_mime in _MIME_CATEGORY_MAP:
                target = _MIME_CATEGORY_MAP[clean_mime].lower()
                if target in by_name:
                    return by_name[target]
            for prefix, cat_name in (
                ("image/", "Images"),
                ("video/", "Videos"),
                ("audio/", "Music"),
            ):
                if clean_mime.startswith(prefix) and cat_name.lower() in by_name:
                    return by_name[cat_name.lower()]

        return by_name.get("other", categories[-1])
