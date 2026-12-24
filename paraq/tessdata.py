"""Installing and removing Tesseract language packs.

Packs go into the app's own folder (ocr.user_tessdata_dir()), so no administrator rights
are needed and the Tesseract installation is never touched. They come from Tesseract's
two official collections:

* best - most accurate; what the Paraq installers use by default
* fast - a third of the size or less, 2-3 times quicker, slightly less accurate

A .traineddata file from elsewhere can be added too (install_file).

Command line:  python -m paraq.tessdata --list | --download ukr,pol [--fast] | --add FILE | --remove pol
"""

from __future__ import annotations

import hashlib
import http.client
import logging
import os
import re
import shutil
import threading
from pathlib import Path

from .config import resource_path
from .languages import catalog, language_name, language_script, sources, with_helpers
from .ocr import Cancelled, OcrError, available_languages, run_tesseract, system_tessdata_dir, user_tessdata_dir

log = logging.getLogger("paraq.tessdata")

QUALITIES = {"best": "Most accurate", "fast": "Faster and smaller"}
_CHUNK = 1 << 16
_TRIES = 3


def _file(code: str, folder: Path | None = None) -> Path:
    return (folder or user_tessdata_dir()) / f"{code}.traineddata"


def default_quality() -> str:
    """The collection the installer used for Russian, Kazakh, English and Turkish."""
    for folder in (user_tessdata_dir(), resource_path("tessdata")):
        try:
            quality = (folder / ".quality").read_text("ascii").strip()
        except (OSError, ValueError):
            continue
        if quality in QUALITIES:
            return quality
    return "best"


def installed_quality(code: str) -> str:
    """"best" or "fast" for an installed official pack, "other" for any other file, "" if not installed."""
    langs = available_languages()
    if code not in langs:
        return ""
    folder = langs[code] or system_tessdata_dir()
    lang = catalog().get(code)
    try:
        size = _file(code, folder).stat().st_size if folder else -1
    except OSError:
        size = -1
    if lang:
        for quality, (expected, _sha) in lang.files.items():
            if size == expected:
                return quality
    return "other"


def is_removable(code: str) -> bool:
    """Only files in Paraq's own folder are removed, never those of the Tesseract installation."""
    return _file(code).is_file()


def installed_scripts() -> set[str]:
    """Scripts that at least one installed OCR language is written in."""
    return {language_script(code) for code in available_languages()} - {""}


# ---------------------------------------------------------------------------
# downloading
# ---------------------------------------------------------------------------

def _ssl_context():
    """The system's certificates plus certifi's: a packaged Mac app finds none of the system's."""
    import ssl

    ctx = ssl.create_default_context()
    try:
        import certifi

        ctx.load_verify_locations(certifi.where())
    except (ImportError, OSError, ssl.SSLError):
        pass
    return ctx


def _urls(code: str, quality: str) -> list[str]:
    src, path = sources()[quality], catalog()[code].path
    return [
        f"https://raw.githubusercontent.com/{src['repo']}/{src['commit']}/{path}.traineddata",
        f"https://github.com/{src['repo']}/raw/{src['commit']}/{path}.traineddata",
    ]


def _fetch(url: str, dest: Path, size: int, sha: str, report, cancel: threading.Event | None) -> None:
    """Download one file and check it against its size and git checksum."""
    import urllib.request

    digest = hashlib.sha1(b"blob %d\0" % size)
    got = 0
    req = urllib.request.Request(url, headers={"User-Agent": "Paraq"})
    with urllib.request.urlopen(req, timeout=20, context=_ssl_context()) as resp, open(dest, "wb") as out:
        while chunk := resp.read(_CHUNK):
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            out.write(chunk)
            digest.update(chunk)
            got += len(chunk)
            report(got)
    if got != size or digest.hexdigest() != sha:
        raise OSError(f"the file arrived damaged ({got:,} of {size:,} bytes)")


def _put_in_place(tmp: Path, code: str) -> None:
    try:
        os.replace(tmp, _file(code))
    except PermissionError:
        raise OcrError(
            f"The {language_name(code)} language file is in use. Wait until OCR has finished, then try again."
        ) from None


def download_size(codes: list[str], quality: str) -> int:
    """Bytes that install() would download."""
    return sum(catalog()[c].size(quality) for c in _missing(codes, quality))


def _missing(codes: list[str], quality: str) -> list[str]:
    """What has to be fetched: the languages themselves in this quality, and helpers that are absent."""
    out = []
    for c in with_helpers(codes):
        have = installed_quality(c)
        if (c in codes and have != quality) or not have:
            out.append(c)
    return out


def install(codes: list[str], quality: str = "", progress=None, cancel: threading.Event | None = None) -> list[str]:
    """Download languages (and the packs they depend on) into Paraq's folder.

    A language that is already there in the other quality is replaced. Files are fetched one
    after another; those finished before an error or a cancel stay installed.
    """
    quality = quality or default_quality()
    unknown = [c for c in codes if c not in catalog()]
    if unknown:
        raise OcrError(f"Not an official Tesseract language: {', '.join(unknown)}")
    todo = _missing(codes, quality)
    total = sum(catalog()[c].size(quality) for c in todo)
    before = 0
    try:
        for code in todo:
            lang = catalog()[code]
            size, sha = lang.files[quality]
            tmp = _file(code).with_suffix(".part")

            def report(got: int, start=before, name=lang.name):
                if progress:
                    progress(f"Downloading {name}", start + got, total)

            report(0)
            error: Exception | None = None
            urls = _urls(code, quality)
            for attempt in range(_TRIES):
                if attempt and cancel is not None and cancel.wait(attempt):
                    raise Cancelled()
                try:
                    _fetch(urls[attempt % len(urls)], tmp, size, sha, report, cancel)
                    error = None
                    break
                except (OSError, http.client.HTTPException) as e:  # also URLError, timeouts, TLS problems
                    log.warning("download of %s failed: %s", code, e)
                    error = e
            if error is not None:
                tmp.unlink(missing_ok=True)
                raise OcrError(
                    f"Could not download {lang.name}.\n\n{error}\n\n"
                    "Check the internet connection; a firewall or proxy may be blocking raw.githubusercontent.com."
                )
            _put_in_place(tmp, code)
            log.info("installed OCR language %s (%s, %.1f MB)", code, quality, size / 1e6)
            before += size
    except Cancelled:
        for code in todo:
            _file(code).with_suffix(".part").unlink(missing_ok=True)
        raise
    finally:
        available_languages(refresh=True)
    return todo


# ---------------------------------------------------------------------------
# files from elsewhere, removing
# ---------------------------------------------------------------------------

def code_for_file(path: Path | str) -> str:
    """The language code a file is installed under: its name, in characters Tesseract accepts."""
    stem = Path(path).name.removesuffix(".traineddata")
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", stem).strip("_") or "custom"


def install_file(path: Path | str) -> str:
    """Add a .traineddata file from disk after checking that Tesseract can load it."""
    path = Path(path)
    code = code_for_file(path)
    target = _file(code)
    if path.resolve() == target.resolve():
        return code
    # Tried out in a folder of its own, so that a bad file never replaces a good one.
    trial = user_tessdata_dir() / ".trial"
    shutil.rmtree(trial, ignore_errors=True)
    trial.mkdir()
    try:
        shutil.copyfile(path, _file(code, trial))
        blank = b"P5\n64 64\n255\n" + b"\xff" * (64 * 64)
        try:
            run_tesseract(blank, [code], trial)
        except OcrError as e:
            raise OcrError(f"Tesseract cannot use {path.name}.\n\n{e}") from None
        _put_in_place(_file(code, trial), code)
    except OSError as e:
        raise OcrError(f"Could not add {path.name}: {e}") from None
    finally:
        shutil.rmtree(trial, ignore_errors=True)
        available_languages(refresh=True)
    log.info("added OCR language %s from %s", code, path)
    return code


def remove(code: str) -> None:
    try:
        _file(code).unlink(missing_ok=True)
    except PermissionError:
        raise OcrError(
            f"The {language_name(code)} language file is in use. Wait until OCR has finished, then try again."
        ) from None
    finally:
        available_languages(refresh=True)
    log.info("removed OCR language %s", code)


# ---------------------------------------------------------------------------
# command line
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    import argparse
    import sys

    ap = argparse.ArgumentParser(prog="python -m paraq.tessdata", description="OCR languages for Paraq")
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--list", action="store_true", help="show all languages and which are installed")
    group.add_argument("--download", metavar="CODES", help="download languages, e.g. ukr,pol")
    group.add_argument("--add", metavar="FILE", help="add a .traineddata file from disk")
    group.add_argument("--remove", metavar="CODE", help="remove a language from Paraq's folder")
    ap.add_argument("--fast", action="store_true", help="download the smaller, faster files")
    args = ap.parse_args(argv)
    try:
        if args.list:
            quality = "fast" if args.fast else default_quality()
            for lang in sorted(catalog().values(), key=lambda l: (l.whole_script, l.name)):
                have = installed_quality(lang.code)
                print(f"{'*' if have else ' '} {lang.code:20} {lang.name:40} {have or f'{lang.size(quality) / 1e6:.1f} MB'}")
            for code in sorted(set(available_languages()) - set(catalog())):
                print(f"* {code:20} {'(added from a file)':40} other")
        elif args.download:
            def progress(stage, done, total):
                print(f"\r  {stage}: {done / 1e6:.1f} of {total / 1e6:.1f} MB      ", end="", file=sys.stderr, flush=True)

            codes = [c for c in re.split(r"[,+\s]+", args.download) if c]
            got = install(codes, "fast" if args.fast else "", progress)
            print(file=sys.stderr)
            print("Installed: " + ", ".join(got) if got else "Already installed.")
        elif args.add:
            print(f"Added as: {install_file(args.add)}")
        else:
            if not is_removable(args.remove):
                print(f"{args.remove} is not in Paraq's folder ({user_tessdata_dir()}).")
                return 1
            remove(args.remove)
            print(f"Removed: {args.remove}")
    except OcrError as e:
        print(f"\n{e}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
