import pytest
from pydantic import ValidationError

from freppy.models import BuildConfig, Outline


@pytest.mark.parametrize(
    "bad",
    [{"shape": "rect", "width": 20}, {"shape": "circle"}, {"shape": "polygon", "points": [(0, 0)]},
     {"width": 0}, {"corner": -1}],
)  # fmt: skip
def test_an_incomplete_edge_is_refused(bad):
    with pytest.raises(ValidationError):
        Outline(**bad)


def test_edge_and_layers_are_left_to_the_description_by_default():
    assert BuildConfig().outline is None and BuildConfig().layers is None
    assert Outline().shape == "fit"
    with pytest.raises(ValidationError):
        BuildConfig(layers=3)
