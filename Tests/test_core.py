"""Basic unit tests for jobs.models validators (design doc §3.3, §23.3)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Coordinator"))

from moviebar.jobs.models import Job, JobState, validate_frames, validate_size  # noqa: E402


def test_validate_frames_accepts_4n_plus_1():
    for n in (1, 5, 9, 13, 21, 41, 81, 101):
        assert validate_frames(n) is None


def test_validate_frames_rejects_and_suggests_nearest():
    assert validate_frames(20) == 21
    assert validate_frames(80) == 81
    assert validate_frames(0) == 1


def test_validate_size_multiple_of_16():
    assert validate_size(832, 480, 16) is True
    assert validate_size(831, 480, 16) is False


def test_validate_size_multiple_of_32_for_ti2v():
    assert validate_size(1280, 704, 32) is True
    assert validate_size(1280, 720, 32) is False


def test_job_state_machine_rejects_invalid_transition():
    from moviebar.jobs.models import GenerationParams

    job = Job.new("m1", GenerationParams())
    assert job.state == JobState.QUEUED
    job.transition(JobState.ADMITTED)
    try:
        job.transition(JobState.SUCCEEDED)  # not a valid direct transition
        raise AssertionError("expected ValueError")
    except ValueError:
        pass


def test_job_state_machine_happy_path():
    from moviebar.jobs.models import GenerationParams

    job = Job.new("m1", GenerationParams())
    for state in (JobState.ADMITTED, JobState.LOADING, JobState.RUNNING, JobState.FINALIZING, JobState.SUCCEEDED):
        job.transition(state)
    assert job.state == JobState.SUCCEEDED
    assert job.finished_at is not None
