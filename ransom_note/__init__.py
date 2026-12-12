"""audio ransom note — vocal splice engine.

core package is stdlib-only on purpose: heavy models (demucs, whisper) run as
subprocesses in their own venvs, so the database/manifest/segmentation layer
never breaks because a torch install did. see SPEC.md.
"""
