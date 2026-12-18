import hashlib
import os

from psycopg.sql import Identifier


def get_schema_name():
    """Build an app schema name within PostgreSQL's 63-byte identifier limit."""
    pgappname = os.environ.get("PGAPPNAME", "my_app")
    pguser = os.environ.get("PGUSER", "").replace("-", "")
    schema_name = f"{pgappname}_schema_{pguser}"
    encoded_name = schema_name.encode("utf-8")
    if len(encoded_name) <= 63:
        return schema_name
    suffix = hashlib.sha256(encoded_name).hexdigest()[:16]
    prefix = encoded_name[: 63 - len(suffix) - 1].decode("utf-8", errors="ignore")
    return f"{prefix}_{suffix}"


def get_search_path_option():
    """libpq `options` that set search_path to the app schema, quoted like ensure_schema.

    Unquoted, Postgres would lowercase the name, so any uppercase character
    (e.g. in an email PGUSER) would point search_path at a different schema
    than the one ensure_schema creates.
    """
    return f"-c search_path={Identifier(get_schema_name()).as_string()}"
