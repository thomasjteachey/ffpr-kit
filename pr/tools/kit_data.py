"""A data table the kit ships (pr/data), read by a porter: present, or a loud error.

A plain module (not part of the prkit package) so a generator bundle, which copies the tool modules its entry points
import (gen_bundle.copy_tools), carries it with every reader.
"""
import os


class KitDataMissing(FileNotFoundError):
    """A data table the kit ships isn't where a tool reads it: a port without it would quietly leave out what the
    table gives (a generator bundle that didn't copy it, a checkout without it)."""


def kit_data(path, what):
    """path, when the file is there; else KitDataMissing naming it and `what` it gives the port."""
    if not os.path.isfile(path):
        raise KitDataMissing(f"{path} not found ({what}): the kit ships it in pr/data; a bundle that ports in the "
                             "game must copy it into its own data folder")
    return path
