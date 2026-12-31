"""Pick IPOs by the year and month their issue closed (page 5)."""

import calendar

import pandas as pd

ISSUE_END_COLUMN = "Issue End"
MONTH_NAMES = {number: calendar.month_name[number] for number in range(1, 13)}


def issue_end_years(ipos: pd.DataFrame) -> list[int]:
    """Years that have at least one issue end date, newest first."""
    return sorted(ipos[ISSUE_END_COLUMN].dropna().dt.year.unique().tolist(), reverse=True)


def filter_by_issue_end(ipos: pd.DataFrame, years: list[int], months: list[int]) -> pd.DataFrame:
    """IPOs whose issue ended in the given years and months. An empty list means 'any'."""
    issue_end = ipos[ISSUE_END_COLUMN]
    selected = issue_end.notna()
    if years:
        selected &= issue_end.dt.year.isin(years)
    if months:
        selected &= issue_end.dt.month.isin(months)
    return ipos[selected].reset_index(drop=True)


def describe_selection(years: list[int], months: list[int]) -> str:
    """Short label such as 'Nov, Dec 2026', '2025, 2026' or 'Dec (all years)'."""
    month_text = ", ".join(MONTH_NAMES[month][:3] for month in sorted(months))
    year_text = ", ".join(str(year) for year in sorted(years))
    if not years:
        return f"{month_text} (all years)" if months else "all dates"
    return f"{month_text} {year_text}".strip()
