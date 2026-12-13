"""Manage the optional metadata credential without starting the server."""

import getpass
import re
import sys
import warnings

import tunnel_keys


def valid_token(value):
    return bool(
        value
        and re.fullmatch(r"[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", value)
        and len(value) <= 4096
    )


def configure(*, forget):
    if not tunnel_keys.available():
        sys.exit("Install secret-tool and busctl and unlock your desktop keyring.")
    if forget:
        if not tunnel_keys.forget(tunnel_keys.TMDB):
            sys.exit("Could not remove the TMDB token. Check your desktop keyring.")
        print("Removed the TMDB token.")
        return
    print("Copy the API Read Access Token from https://www.themoviedb.org/settings/api")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            token = getpass.getpass("TMDB token (hidden) > ").strip()
        except getpass.GetPassWarning:
            sys.exit("Use a terminal with hidden input.")
    if not valid_token(token):
        sys.exit("Expected a TMDB API Read Access Token. The short API key cannot be used here.")
    if not tunnel_keys.save(tunnel_keys.TMDB, token):
        sys.exit("Could not verify storage. Check your desktop keyring.")
    print("TMDB token saved. The first search will check access.")
