from __future__ import annotations

import contextlib
import pathlib
import shutil
import zipfile

from .progress import log


def archive_path(folder: pathlib.Path) -> pathlib.Path:
    """
    Path of the archive of a working folder: its name followed by ".zip".

    The name is built by appending and not with with_suffix(), which
    replaces everything after the last dot: for a PGN named
    "game-2026.11.18.pgn", the folder "analysis-game-2026.11.18-..."
    gave "analysis-game-2026.11.zip", whereas shutil.make_archive does
    write "<folder>.zip".
    """
    return folder.with_name(folder.name + ".zip")


def archive_folder(folder: pathlib.Path, keep: bool) -> pathlib.Path:
    """
    Compresses the working folder into a zip, checks it, then deletes it.

    The folder is only destroyed if the archive reads back without error
    and does contain the summary. When in doubt, everything is kept and
    reported.

    The archive is first written under a temporary name,
    ".<folder>.partial.zip", next to the folder; it only takes its final
    name once checked. An interruption (Ctrl-C) or a failure therefore
    never leaves a truncated zip under the name of an archive: the
    temporary archive is removed, the working folder stays.
    """
    archive = archive_path(folder)
    if archive.exists():
        raise SystemExit(
            "The archive %s already exists, folder kept." % archive
        )

    # Base of the temporary name: shutil.make_archive appends ".zip" to it.
    # The paths stored in the zip only depend on base_dir, they stay those
    # of the working folder.
    partial_base = folder.with_name(".%s.partial" % folder.name)
    partial_archive = archive_path(partial_base)

    log("Creating the archive: %s" % archive)
    try:
        try:
            shutil.make_archive(
                str(partial_base),
                "zip",
                root_dir=folder.parent,
                base_dir=folder.name,
            )
        except (OSError, shutil.Error) as err:
            raise SystemExit(
                "Failed to create the archive, folder kept: %s" % err
            ) from err

        try:
            with zipfile.ZipFile(partial_archive) as z:
                corrupt = z.testzip()
                names = z.namelist()
        except (OSError, zipfile.BadZipFile) as err:
            raise SystemExit(
                "Unreadable archive, folder kept: %s" % err
            ) from err

        expected = "%s/summary.md" % folder.name
        if corrupt is not None or expected not in names:
            raise SystemExit(
                "Incomplete or corrupt archive (%s), folder "
                "kept." % (corrupt or "summary missing")
            )

        # Renaming within the same directory: the archive appears all at
        # once, complete and checked.
        try:
            partial_archive.replace(archive)
        except OSError as err:
            raise SystemExit(
                "Valid archive but cannot rename it to %s, "
                "folder kept: %s" % (archive, err)
            ) from err
    except BaseException:
        # Any stop before the renaming, Ctrl-C included, removes the
        # temporary archive and then goes up unchanged: the working folder,
        # for its part, is kept for diagnosis.
        with contextlib.suppress(OSError):
            partial_archive.unlink()
        raise

    if keep:
        log("Folder kept on request: %s" % folder)
        return archive

    try:
        shutil.rmtree(folder)
    except OSError as err:
        raise SystemExit(
            "Valid archive but cannot delete the folder: %s" % err
        ) from err
    log("Working folder deleted.")
    return archive
