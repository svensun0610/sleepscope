"""Philips Respironics (.rml + .edf) 与 Compumedics (ProFusion .edf + .xml) 导入器单元测试。"""
from __future__ import annotations

import datetime as dt

import numpy as np

from sleepscope.analysis.pipeline import analysis_periods
from sleepscope.io.compumedics import compumedics_hypnogram, is_compumedics_dir, read_compumedics
from sleepscope.io.devices import DEVICE_IMPORTERS
from sleepscope.io.edf import hypnogram_from_annotations, write_edf
from sleepscope.io.philips import is_philips_dir, philips_hypnogram, read_philips
from sleepscope.model import Recording, Signal


def _make_edf(path, start_time: dt.datetime, duration_s: int = 180, flow_offset: float = 0.0):
    fs_flow = 10.0
    fs_spo2 = 1.0
    t_flow = np.arange(int(duration_s * fs_flow)) / fs_flow
    flow = np.sin(2 * np.pi * 0.25 * t_flow) + flow_offset
    spo2 = np.full(int(duration_s * fs_spo2), 96.0, dtype=np.float64)
    sigs = {
        "Flow": Signal("Flow", flow, fs_flow, "L/s"),
        "SpO2": Signal("SpO2", spo2, fs_spo2, "%"),
        "C4-M1": Signal("C4-M1", np.zeros(int(duration_s * 10)), 10.0, "uV"),
    }
    rec = Recording(sigs, start_time=start_time, path=str(path), annotations=[], patient="X X X X")
    write_edf(str(path), rec, record_duration=1.0)


def _sample_philips_rml(use_user_staging: bool = True) -> str:
    staging_tag = "UserStaging" if use_user_staging else "MachineStaging"
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<PatientStudy xmlns="http://www.respironics.com/PatientStudy.xsd">
  <Patient>
    <PatientID>P00123</PatientID>
    <ContactInfo>
      <FirstName>Alice</FirstName>
      <LastName>Example</LastName>
    </ContactInfo>
    <BirthDate>1985-06-15</BirthDate>
    <Gender>Female</Gender>
    <Height>165</Height>
    <Weight>62.5</Weight>
    <NeckSize>34</NeckSize>
    <Comments>Suspected OSA</Comments>
  </Patient>
  <ChannelConfig>
    <Channels>
      <Channel EdfSignal="0"><Label>Flow</Label></Channel>
      <Channel EdfSignal="1"><Label>SpO2</Label></Channel>
      <Channel EdfSignal="2"><Label>C4-M1</Label></Channel>
    </Channels>
  </ChannelConfig>
  <Acquisition>
    <Sessions>
      <Session>
        <RecordingStart>2026-01-10T22:00:00</RecordingStart>
        <Duration>180</Duration>
        <LightsOff>30</LightsOff>
        <LightsOn>150</LightsOn>
        <Segments>
          <Segment>
            <StartTime>2026-01-10T22:00:00</StartTime>
            <Duration>180</Duration>
          </Segment>
        </Segments>
      </Session>
    </Sessions>
  </Acquisition>
  <Diagnoses>
    <Diagnosis>G47.33</Diagnosis>
  </Diagnoses>
  <ScoringData>
    <Events>
      <Event Family="Respiratory" Type="ObstructiveApnea" Start="40" Duration="15"/>
      <Event Family="Respiratory" Type="CentralApnea" Start="60" Duration="12"/>
      <Event Family="Respiratory" Type="MixedApnea" Start="75" Duration="14"/>
      <Event Family="Respiratory" Type="Hypopnea" Start="95" Duration="18"/>
      <Event Family="Respiratory" Type="ObstructiveHypopnea" Start="115" Duration="11"/>
      <Event Family="SpO2" Type="RelativeDesaturation" Start="45" Duration="16">
        <O2Before>97</O2Before>
        <O2Min>90</O2Min>
      </Event>
      <Event Family="Neuro" Type="Arousal" Start="55" Duration="5"/>
      <Event Family="Limb" Type="LegMovement" Start="88" Duration="2">
        <LegMovement EdfSignal="2"/>
      </Event>
      <Event Family="Nasal" Type="Snore" Start="100" Duration="4"/>
      <Event Family="Cardiac" Type="Bradycardia" Start="110" Duration="8"/>
      <Event Family="Cardiac" Type="AtrialFibrillation" Start="120" Duration="10"/>
      <Event Family="Equipment" Type="ChannelFail" Start="130" Duration="20">
        <ChannelFail EdfSignal="1"/>
      </Event>
      <Event Family="Respiratory" Type="ObstructiveApnea" Start="140" Duration="10" Validation="Rejected"/>
      <Event Family="Equipment" Type="Gain" Start="10" Duration="0"/>
      <Event Family="User" Type="Comment" Start="50" Duration="0">
        <Comment>Patient coughed</Comment>
      </Event>
    </Events>
    <StagingData StagingDisplay="NeuroAdultAASM">
      <{staging_tag}>
        <NeuroAdultAASMStaging>
          <Stage Type="Wake" Start="0"/>
          <Stage Type="NonREM1" Start="30"/>
          <Stage Type="NonREM2" Start="60"/>
          <Stage Type="NonREM3" Start="90"/>
          <Stage Type="REM" Start="120"/>
          <Stage Type="Wake" Start="150"/>
        </NeuroAdultAASMStaging>
      </{staging_tag}>
    </StagingData>
  </ScoringData>
  <BodyPositionState>
    <BodyPositionItem Position="Supine" Start="0"/>
    <BodyPositionItem Position="Left" Start="60"/>
    <BodyPositionItem Position="Right" Start="120"/>
  </BodyPositionState>
</PatientStudy>
"""


def _sample_profusion_xml() -> str:
    return """<?xml version="1.0" encoding="UTF-8"?>
<CMPStudyConfig>
  <EpochLength>30</EpochLength>
  <SleepStages>
    <SleepStage>0</SleepStage>
    <SleepStage>1</SleepStage>
    <SleepStage>2</SleepStage>
    <SleepStage>3</SleepStage>
    <SleepStage>4</SleepStage>
    <SleepStage>5</SleepStage>
    <SleepStage>9</SleepStage>
  </SleepStages>
  <ScoredEvents>
    <ScoredEvent>
      <Name>Recording Start Time</Name>
      <Start>0</Start>
      <Duration>0</Duration>
      <Input></Input>
    </ScoredEvent>
    <ScoredEvent>
      <Name>Lights Off</Name>
      <Start>30</Start>
      <Duration>0</Duration>
      <Input></Input>
    </ScoredEvent>
    <ScoredEvent>
      <Name>Obstructive Apnea</Name>
      <Start>40</Start>
      <Duration>15</Duration>
      <Input>Flow</Input>
    </ScoredEvent>
    <ScoredEvent>
      <Name>Central Apnea</Name>
      <Start>60</Start>
      <Duration>12</Duration>
      <Input>Flow</Input>
    </ScoredEvent>
    <ScoredEvent>
      <Name>Mixed Apnea</Name>
      <Start>75</Start>
      <Duration>11</Duration>
      <Input>Flow</Input>
    </ScoredEvent>
    <ScoredEvent>
      <Name>Hypopnea</Name>
      <Start>90</Start>
      <Duration>20</Duration>
      <Input>Flow</Input>
    </ScoredEvent>
    <ScoredEvent>
      <Name>RERA</Name>
      <Start>112</Start>
      <Duration>10</Duration>
      <Input>Flow</Input>
    </ScoredEvent>
    <ScoredEvent>
      <Name>SpO2 desaturation</Name>
      <Start>45</Start>
      <Duration>14</Duration>
      <Input>SpO2</Input>
      <LowestSpO2>89</LowestSpO2>
      <Desaturation>5</Desaturation>
    </ScoredEvent>
    <ScoredEvent>
      <Name>ASDA arousal</Name>
      <Start>55</Start>
      <Duration>4</Duration>
      <Input>C4-M1</Input>
    </ScoredEvent>
    <ScoredEvent>
      <Name>Periodic Leg Movement</Name>
      <Start>125</Start>
      <Duration>15</Duration>
      <Input>Leg</Input>
    </ScoredEvent>
    <ScoredEvent>
      <Name>Limb Movement</Name>
      <Start>142</Start>
      <Duration>2</Duration>
      <Input>Leg</Input>
    </ScoredEvent>
    <ScoredEvent>
      <Name>Snore</Name>
      <Start>150</Start>
      <Duration>6</Duration>
      <Input>Snore</Input>
    </ScoredEvent>
    <ScoredEvent>
      <Name>SpO2 artifact</Name>
      <Start>160</Start>
      <Duration>10</Duration>
      <Input>SpO2</Input>
    </ScoredEvent>
    <ScoredEvent>
      <Name>Lights On</Name>
      <Start>180</Start>
      <Duration>0</Duration>
      <Input></Input>
    </ScoredEvent>
  </ScoredEvents>
</CMPStudyConfig>
"""


def test_philips_detection(tmp_path):
    d_phil = tmp_path / "phil"
    d_phil.mkdir()
    edf_p = d_phil / "study.edf"
    rml_p = d_phil / "study.rml"
    _make_edf(edf_p, dt.datetime(2026, 1, 10, 22, 0, 0), duration_s=180)
    rml_p.write_text(_sample_philips_rml(), encoding="utf-8")

    assert is_philips_dir(str(d_phil)) is True
    assert is_philips_dir(str(rml_p)) is True
    assert DEVICE_IMPORTERS["philips"]["detect"](str(d_phil)) is True
    assert is_compumedics_dir(str(d_phil)) is False

    d_no_edf = tmp_path / "no_edf"
    d_no_edf.mkdir()
    (d_no_edf / "study.rml").write_text(_sample_philips_rml(), encoding="utf-8")
    assert is_philips_dir(str(d_no_edf)) is False

    d_no_rml = tmp_path / "no_rml"
    d_no_rml.mkdir()
    _make_edf(d_no_rml / "study.edf", dt.datetime(2026, 1, 10, 22, 0, 0), duration_s=60)
    assert is_philips_dir(str(d_no_rml)) is False


def test_philips_single_edf_parse(tmp_path):
    edf_p = tmp_path / "study.edf"
    rml_p = tmp_path / "study.rml"
    _make_edf(edf_p, dt.datetime(2026, 1, 10, 22, 0, 0), duration_s=180)
    rml_p.write_text(_sample_philips_rml(use_user_staging=True), encoding="utf-8")

    rec = read_philips(str(tmp_path))
    assert rec.patient == "P00123 Alice Example"
    assert rec.philips_patient["id"] == "P00123"
    assert rec.philips_patient["sex"] == "女"
    assert rec.philips_patient["age"] == "40"
    assert rec.philips_patient["height"] == "165"
    assert rec.philips_patient["weight"] == "62.5"
    assert "G47.33" in rec.philips_patient["diagnosis"]

    hyp = philips_hypnogram(rec, rec.n_epochs)
    assert list(hyp) == [0, 1, 2, 3, 4, 0]
    hyp_ann = hypnogram_from_annotations(rec.annotations, rec.n_epochs)
    assert list(hyp_ann) == [0, 1, 2, 3, 4, 0]

    types = [e.type for e in rec.annotations]
    for expected in (
        "Lights Off",
        "Lights On",
        "Obstructive Apnea",
        "Central Apnea",
        "Mixed Apnea",
        "Hypopnea",
        "Desaturation",
        "Arousal",
        "Limb Movement",
        "Snore",
        "Bradycardia",
        "Atrial Fibrillation",
        "Artifact",
        "Manual",
    ):
        assert expected in types
    # Rejected ObstructiveApnea (start=140) and Gain must be skipped
    assert not any(e.type == "Obstructive Apnea" and e.start == 140.0 for e in rec.annotations)
    assert not any(e.info.get("philips_type") == "Gain" for e in rec.annotations)
    # Hypopnea + ObstructiveHypopnea both map to Hypopnea
    assert sum(1 for e in rec.annotations if e.type == "Hypopnea") == 2

    desat = next(e for e in rec.annotations if e.type == "Desaturation")
    assert desat.info["o2_before"] == 97
    assert desat.info["o2_min"] == 90

    art = next(e for e in rec.annotations if e.type == "Artifact")
    assert art.channel == "spo2"

    # BodyPositionState synthesized as 1 Hz Position channel
    assert "Position" in rec.signals
    pos = rec.signals["Position"].data
    assert pos.shape == (180,)
    assert pos[10] == 0.0
    assert pos[70] == 1.0
    assert pos[130] == 2.0

    # Lights Off/On compatible with analysis_periods
    assert analysis_periods(rec.annotations, rec.duration) == [(30.0, 150.0)]


def test_philips_multisegment_edf_and_machine_staging(tmp_path):
    t0 = dt.datetime(2026, 1, 10, 22, 0, 0)
    # Segment 1: 0..60s (offset 0.0), Segment 2: 70..130s (10s gap filled with NaN)
    _make_edf(tmp_path / "study[001].edf", t0, duration_s=60, flow_offset=1.0)
    _make_edf(tmp_path / "study[002].edf", t0 + dt.timedelta(seconds=70), duration_s=60, flow_offset=5.0)
    (tmp_path / "study.rml").write_text(_sample_philips_rml(use_user_staging=False), encoding="utf-8")

    rec = read_philips(str(tmp_path))
    assert abs(rec.duration - 130.0) < 0.2
    flow = rec.signals["Flow"].data
    # Segment 1 mean around +1.0, gap (60..70s) is NaN, segment 2 mean around +5.0
    assert abs(float(np.mean(flow[100:500])) - 1.0) < 0.2
    assert np.all(np.isnan(flow[610:690]))
    assert abs(float(np.mean(flow[750:1200])) - 5.0) < 0.2

    hyp = philips_hypnogram(rec, rec.n_epochs)
    assert hyp is not None
    assert list(hyp[:4]) == [0, 1, 2, 3]


def test_compumedics_detection_and_parse(tmp_path):
    d_cmp = tmp_path / "cmp"
    d_cmp.mkdir()
    edf_p = d_cmp / "case01.edf"
    xml_p = d_cmp / "case01-profusion.xml"
    _make_edf(edf_p, dt.datetime(2026, 1, 11, 23, 0, 0), duration_s=210)
    xml_p.write_text(_sample_profusion_xml(), encoding="utf-8")

    assert is_compumedics_dir(str(d_cmp)) is True
    assert is_compumedics_dir(str(xml_p)) is True
    assert is_compumedics_dir(str(edf_p)) is True
    assert DEVICE_IMPORTERS["compumedics"]["detect"](str(d_cmp)) is True
    assert is_philips_dir(str(d_cmp)) is False

    # Unrelated XML should not match
    d_bad = tmp_path / "bad_xml"
    d_bad.mkdir()
    _make_edf(d_bad / "case02.edf", dt.datetime(2026, 1, 11, 23, 0, 0), duration_s=60)
    (d_bad / "other.xml").write_text("<Root><Item/></Root>", encoding="utf-8")
    assert is_compumedics_dir(str(d_bad)) is False

    rec = read_compumedics(str(d_cmp))
    hyp = compumedics_hypnogram(rec, rec.n_epochs)
    # 0->W(0), 1->N1(1), 2->N2(2), 3->N3(3), 4->N3(3), 5->REM(4), 9->unscored(-1)
    assert list(hyp) == [0, 1, 2, 3, 3, 4, -1]
    hyp_ann = hypnogram_from_annotations(rec.annotations, rec.n_epochs)
    assert list(hyp_ann) == [0, 1, 2, 3, 3, 4, -1]

    types = [e.type for e in rec.annotations]
    for expected in (
        "Lights Off",
        "Lights On",
        "Obstructive Apnea",
        "Central Apnea",
        "Mixed Apnea",
        "Hypopnea",
        "RERA",
        "Desaturation",
        "Arousal",
        "PLM",
        "Limb Movement",
        "Snore",
        "Artifact",
    ):
        assert expected in types
    assert not any(e.info.get("compumedics_name") == "Recording Start Time" for e in rec.annotations)

    desat = next(e for e in rec.annotations if e.type == "Desaturation")
    assert desat.info["lowest_spo2"] == 89.0
    assert desat.info["desaturation"] == 5.0

    art = next(e for e in rec.annotations if e.type == "Artifact")
    assert art.channel == "spo2"

    assert analysis_periods(rec.annotations, rec.duration) == [(30.0, 180.0)]


def test_philips_unknown_event_type_logged(tmp_path, caplog):
    import logging

    _make_edf(tmp_path / "study.edf", dt.datetime(2026, 1, 10, 22, 0, 0), duration_s=120)
    raw_rml = _sample_philips_rml(use_user_staging=True)
    target = '<Event Family="Equipment" Type="Gain" Start="10" Duration="0"/>'
    assert target in raw_rml
    rml = raw_rml.replace(
        target,
        '<Event Family="Equipment" Type="FutureVendorEventX" Start="10" Duration="2"/>',
    )
    (tmp_path / "study.rml").write_text(rml, encoding="utf-8")

    with caplog.at_level(logging.INFO, logger="sleepscope.io.philips"):
        rec = read_philips(str(tmp_path))

    assert not any(e.info.get("philips_type") == "FutureVendorEventX" for e in rec.annotations)
    assert "FutureVendorEventX" in caplog.text
