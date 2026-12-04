import pytest

from core.hull import max_hull, patch_ceiling


def test_malfunctions_do_not_reduce_max() -> None:
    # ТЗ (ред.): поломки максимальную прочность НЕ снижают
    assert max_hull(1000, 0) == 1000
    assert max_hull(1000, 4) == 1000
    assert max_hull(100, 100) == 100


def test_patch_ceiling_minus_5_pct_per_malfunction() -> None:
    # ТЗ: «Залатать» восстанавливает до максимум − 5% за поломку
    assert patch_ceiling(1000, 0) == 1000
    assert patch_ceiling(1000, 1) == 950
    assert patch_ceiling(1000, 2) == 900
    assert patch_ceiling(1000, 4) == 800


def test_patch_ceiling_never_below_one() -> None:
    assert patch_ceiling(100, 25) == 1
    assert patch_ceiling(100, 100) == 1


def test_invalid_args() -> None:
    with pytest.raises(ValueError):
        max_hull(-1, 0)
    with pytest.raises(ValueError):
        max_hull(100, -1)
    with pytest.raises(ValueError):
        patch_ceiling(100, -1)
    with pytest.raises(ValueError):
        patch_ceiling(100, 1, penalty_pct=101)
