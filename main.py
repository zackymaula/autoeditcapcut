"""Entry point for CapCut Auto Editor desktop application."""

from __future__ import annotations

from pathlib import Path

from app.gui import CapCutAutoEditorApp


def main() -> None:
    project_root = Path(__file__).resolve().parent
    app = CapCutAutoEditorApp(project_root=project_root)
    app.mainloop()


if __name__ == "__main__":
    main()
