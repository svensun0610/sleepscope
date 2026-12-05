"""synthetic.generate() 基本自检：返回结构正确、事件和分期落在合理范围内。"""
import numpy as np

from sleepscope.model import Event
from sleepscope.synthetic import generate


def test_generate_returns_expected_shape():
    rec, hyp, truth = generate(hours=1.0, seed=1, severity=10.0)
    assert rec.duration == 3600.0
    assert len(hyp) == rec.n_epochs
    assert all(isinstance(e, Event) for e in truth)
    # 事件应该都落在记录时长内
    for e in truth:
        assert 0 <= e.start < rec.duration


def test_generate_is_deterministic_with_seed():
    rec1, hyp1, truth1 = generate(hours=0.5, seed=42, severity=15.0)
    rec2, hyp2, truth2 = generate(hours=0.5, seed=42, severity=15.0)
    assert np.array_equal(hyp1, hyp2)
    assert len(truth1) == len(truth2)
    assert [e.start for e in truth1] == [e.start for e in truth2]


def test_generate_severity_roughly_controls_event_rate():
    """severity 参数大致对应目标 AHI，低/高两档的事件数应该明显不同。"""
    _, hyp_lo, truth_lo = generate(hours=2.0, seed=1, severity=5.0)
    _, hyp_hi, truth_hi = generate(hours=2.0, seed=1, severity=40.0)
    assert len(truth_hi) > len(truth_lo)
