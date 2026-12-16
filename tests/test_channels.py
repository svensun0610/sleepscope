"""channels.auto_map() 通道角色自动识别测试。"""
from sleepscope.channels import auto_map


def test_auto_map_common_psg_labels():
    labels = ["C4-M1", "E1-M2", "Chin 1-F", "Nasal Pressure", "Thorax", "Abdomen",
              "SpO2", "Pulse", "ECG", "Leg", "Position", "Snore", "Pleth"]
    mapping = auto_map(labels)
    assert mapping["eeg"] == "C4-M1"
    assert mapping["eog"] == "E1-M2"
    assert mapping["emg_chin"] == "Chin 1-F"
    assert mapping["flow"] == "Nasal Pressure"
    assert mapping["thorax"] == "Thorax"
    assert mapping["abdomen"] == "Abdomen"
    assert mapping["spo2"] == "SpO2"
    assert mapping["pulse"] == "Pulse"
    assert mapping["ecg"] == "ECG"


def test_auto_map_ignores_edf_annotations_channel():
    mapping = auto_map(["C4-M1", "EDF Annotations"])
    assert "EDF Annotations" not in mapping.values()


def test_auto_map_no_duplicate_assignment():
    """同一个物理通道不应该被映射给两个不同角色。"""
    labels = ["SpO2", "Pulse", "C4-M1"]
    mapping = auto_map(labels)
    assert len(set(mapping.values())) == len(mapping)


def test_auto_map_empty_input():
    assert auto_map([]) == {}
