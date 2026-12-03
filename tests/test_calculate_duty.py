import pytest

from fan_controller import calculate_duty

T_MIN, T_MAX, MIN_DUTY = 48, 62, 35


def duty(temp, load=0.0, throttle=0):
    return calculate_duty(temp, load, throttle, T_MIN, T_MAX, MIN_DUTY)


def test_off_below_t_min():
    assert duty(40) == 0


def test_starts_at_min_duty_at_t_min():
    assert duty(T_MIN) == MIN_DUTY


def test_linear_between_limits():
    assert duty(55) == 67  # 35 + 7 * 65 / 14, truncated


def test_full_speed_at_and_above_t_max():
    assert duty(T_MAX) == 100
    assert duty(80) == 100


def test_high_load_raises_minimum_once_running():
    assert duty(T_MIN, load=5) == 50


def test_high_load_does_not_start_fan_when_cold():
    assert duty(40, load=5) == 0


def test_critical_load_forces_full_speed():
    assert duty(40, load=11) == 100


@pytest.mark.parametrize("flags", [0x2, 0x4, 0x6])
def test_throttling_forces_full_speed(flags):
    assert duty(40, throttle=flags) == 100


def test_unrelated_throttle_flag_is_ignored():
    assert duty(40, throttle=0x1) == 0  # under-voltage only


def test_duty_stays_within_bounds_and_never_decreases_with_temperature():
    values = [duty(t / 2) for t in range(60, 180)]
    assert all(0 <= v <= 100 for v in values)
    assert values == sorted(values)