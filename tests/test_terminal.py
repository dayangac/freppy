import pytest

from freppy.terminal import fail, plain


@pytest.mark.parametrize(
    ("text", "shown"),
    [
        ("R1\x1b[2J\x0710k", "R1 [2J 10k"),
        ("\n two\r\nlines \x9b", "two lines"),
        ("47 µF ±10 %", "47 µF ±10 %"),
        (12, "12"),
    ],
)
def test_control_codes_never_reach_the_terminal(text, shown):
    assert plain(text) == shown


def test_an_error_is_cleaned_and_ends_with_code_2(capsys):
    assert fail("no board\x1b[31m here").exit_code == 2
    seen = capsys.readouterr()
    assert seen.err == "error: no board [31m here\n"
    assert seen.out == ""
