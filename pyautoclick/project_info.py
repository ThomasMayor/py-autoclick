"""Project and author metadata shown in the About tab.

Pure constants, no imports, so every layer may read them. The version itself
stays in :data:`pyautoclick.__version__`. Values duplicated in
``pyproject.toml`` are kept in sync by ``tests/test_project_info.py``.
"""

from __future__ import annotations

from typing import Final

PROJECT_URL: Final = "https://github.com/ThomasMayor/py-autoclick"

AUTHOR_NAME: Final = "Thomas Mayor"
AUTHOR_EMAIL: Final = "thomas.mayor.ge@gmail.com"
AUTHOR_GITHUB_URL: Final = "https://github.com/ThomasMayor"
AUTHOR_LINKEDIN_URL: Final = "https://www.linkedin.com/in/thomasmayor/"
