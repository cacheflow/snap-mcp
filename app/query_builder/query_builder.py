

def sql_string(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _like_pattern(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return sql_string(f"%{escaped.upper()}%")


def _ci_equals(field: str, value: str) -> str:
    return f"UPPER({field}) = {sql_string(value.upper())}"


def _ci_contains(field: str, value: str) -> str:
    return f"UPPER({field}) LIKE {_like_pattern(value)} ESCAPE '\\'"