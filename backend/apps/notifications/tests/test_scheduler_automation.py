from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone

from apps.governance.models import GovernanceActionPoint, GovernanceEvidence
from apps.governance.services.governance_evidence_service import (
    GovernanceEvidenceService,
)
from apps.identity.models import User
from apps.notifications.models import (
    EmailConfiguration,
    EmailDeliveryRecord,
    ScheduledSlotExecution,
)
from apps.notifications.selectors.email_selectors import get_schedule_overview_dto
from apps.notifications.services.reminder_scheduler_service import (
    ReminderSchedulerService,
)
from apps.notifications.services.scheduler_daemon import ScheduledReminderDaemon
from apps.notifications.services.smtp_service import SMTPService
from apps.organization.models import Circle

IST_TZ = ZoneInfo("Asia/Kolkata")


@pytest.fixture
def circle(db):
    return Circle.objects.create(name="Punjab Operations Circle", code="PB-01")


@pytest.fixture
def test_setup(db, circle):
    admin = User.objects.create_user(
        username="admin_schedule_tester",
        email="admin.tester@pratap.co.in",
        role=User.Role.SUPER_ADMIN,
        circle=circle,
    )

    owner = User.objects.create_user(
        username="vikram_aditya",
        email="vikram.aditya@pratap.co.in",
        first_name="Vikram",
        last_name="Aditya",
        role=User.Role.ACTION_OWNER,
        circle=circle,
    )

    task1 = GovernanceActionPoint.objects.create(
        action_id="ACT-PB-801",
        circle=circle,
        owner=owner,
        action_point="Perform quarterly transformer maintenance",
        status=GovernanceActionPoint.Status.OPEN,
        priority=GovernanceActionPoint.Priority.HIGH,
        target_closure_date=timezone.localdate() + timedelta(days=5),
        current_target_date=timezone.localdate() + timedelta(days=5),
    )

    task2 = GovernanceActionPoint.objects.create(
        action_id="ACT-PB-802",
        circle=circle,
        owner=owner,
        action_point="Upgrade backup lithium battery bank",
        status=GovernanceActionPoint.Status.WIP,
        priority=GovernanceActionPoint.Priority.MEDIUM,
        target_closure_date=timezone.localdate() - timedelta(days=2),
        current_target_date=timezone.localdate() - timedelta(days=2),
    )

    return {
        "admin": admin,
        "owner": owner,
        "circle": circle,
        "task1": task1,
        "task2": task2,
    }


@pytest.mark.django_db
class TestSchedulerAutomation:
    """
    CRITICAL VERIFICATION: Safe automated test suite with mocked email transport.
    Zero real SMTP calls are ever invoked.
    """

    def test_saved_schedule_loaded_dynamically(self, db):
        """1. A saved schedule in the database is immediately and dynamically loaded by the scheduler."""
        EmailConfiguration.get_solo()
        new_matrix = {
            "Monday": ["10:30"],
            "Wednesday": ["14:00"],
            "Friday": ["09:00", "16:00"],
        }
        ReminderSchedulerService.update_weekly_schedule(new_matrix)

        loaded = ReminderSchedulerService.get_configured_schedule()
        assert loaded == new_matrix
        assert "Monday:10:30" in ReminderSchedulerService.get_all_slot_labels()
        assert "Friday:16:00" in ReminderSchedulerService.get_all_slot_labels()

    def test_next_execution_time_calculated_correctly_in_ist(self, db):
        """2 & 3. Verifies next execution time calculation in Asia/Kolkata timezone."""
        config = EmailConfiguration.get_solo()
        config.reminder_schedule = {
            "Wednesday": ["11:00"],
            "Friday": ["10:00"],
            "Saturday": ["09:00"],
        }
        config.save()

        # Simulated time: Wednesday Nov 4, 2026 at 09:30 AM IST (before 11:00 AM)
        simulated_now = datetime(2026, 11, 4, 9, 30, tzinfo=IST_TZ)
        next_dt, next_slot = ReminderSchedulerService.calculate_next_scheduled_run(simulated_now)

        assert next_slot == "Wednesday:11:00"
        assert next_dt.tzinfo == IST_TZ
        assert next_dt.hour == 11
        assert next_dt.minute == 0

        # Simulated time: Wednesday Nov 4, 2026 at 12:00 PM IST (after 11:00 AM)
        simulated_after = datetime(2026, 11, 4, 12, 0, tzinfo=IST_TZ)
        next_dt2, next_slot2 = ReminderSchedulerService.calculate_next_scheduled_run(simulated_after)

        assert next_slot2 == "Friday:10:00"
        assert next_dt2.strftime("%A") == "Friday"
        assert next_dt2.hour == 10

    def test_premature_execution_prevented(self, db, test_setup):
        """
        4. Verifies that a schedule is NEVER executed before its configured time.
        If configured for 10:00 AM, it is NOT due at 09:55 AM.
        """
        config = EmailConfiguration.get_solo()
        config.reminder_schedule = {
            "Friday": ["10:00"],
        }
        config.save()

        # Simulated time: Friday Nov 6, 2026 at 09:55 AM IST (5 minutes before configured time)
        simulated_early = datetime(2026, 11, 6, 9, 55, tzinfo=IST_TZ)

        with patch.object(SMTPService, "send_html_email") as mock_send:
            due_slots = ReminderSchedulerService.get_due_slots(simulated_early)
            assert len(due_slots) == 0

            res = ReminderSchedulerService.process_due_schedules(simulated_early)
            assert res["due_slots_count"] == 0
            assert mock_send.call_count == 0

    def test_due_schedule_detected_and_mocked_delivery_executed(self, db, test_setup):
        """
        5 & 6. Verifies that when simulated time arrives at or slightly after configured time,
        the scheduler automatically picks up the due slot and executes delivery.
        """
        config = EmailConfiguration.get_solo()
        config.reminder_schedule = {
            "Friday": ["10:00"],
        }
        config.save()

        # Simulated time: Friday Nov 6, 2026 at 10:01 AM IST
        simulated_due = datetime(2026, 11, 6, 10, 1, tzinfo=IST_TZ)

        with patch.object(SMTPService, "send_html_email") as mock_send:
            mock_send.return_value = (
                True,
                EmailDeliveryRecord.objects.create(
                    recipient_email="vikram.aditya@pratap.co.in",
                    subject="Mocked Reminder",
                    status=EmailDeliveryRecord.Status.SENT,
                    notification_type=EmailDeliveryRecord.NotificationType.TASK_REMINDER,
                ),
            )

            due_slots = ReminderSchedulerService.get_due_slots(simulated_due)
            assert len(due_slots) == 1
            assert due_slots[0]["slot_label"] == "Friday:10:00"

            res = ReminderSchedulerService.process_due_schedules(simulated_due, trigger_source="daemon_test")
            assert res["success"] is True
            assert res["due_slots_count"] == 1

            # Exactly 1 consolidated email sent to Vikram Aditya
            assert mock_send.call_count == 1
            call_kwargs = mock_send.call_args[1]
            assert call_kwargs["recipient_email"] == "vikram.aditya@pratap.co.in"

            # Check that ScheduledSlotExecution recorded completion
            exec_record = ScheduledSlotExecution.objects.filter(slot_key="2026-W45:Friday:10:00").first()
            assert exec_record is not None
            assert exec_record.status == ScheduledSlotExecution.Status.COMPLETED
            assert exec_record.sent_count == 1
            assert exec_record.failed_count == 0
            assert exec_record.completed_at is not None

    def test_duplicate_execution_prevented_across_concurrent_workers(self, db, test_setup):
        """
        7. Verifies that concurrent attempts to process the exact same slot
        are locked by ScheduledSlotExecution, preventing duplicate sends.
        """
        config = EmailConfiguration.get_solo()
        config.reminder_schedule = {
            "Friday": ["10:00"],
        }
        config.save()

        simulated_due = datetime(2026, 11, 6, 10, 2, tzinfo=IST_TZ)

        with patch.object(SMTPService, "send_html_email") as mock_send:
            mock_send.return_value = (
                True,
                EmailDeliveryRecord.objects.create(
                    recipient_email="vikram.aditya@pratap.co.in",
                    subject="Mocked Reminder",
                    status=EmailDeliveryRecord.Status.SENT,
                    notification_type=EmailDeliveryRecord.NotificationType.TASK_REMINDER,
                ),
            )

            # First worker processes the slot
            res1 = ReminderSchedulerService.process_due_schedules(simulated_due, trigger_source="worker_1")
            assert res1["due_slots_count"] == 1
            assert mock_send.call_count == 1

            # Second worker checks 10 seconds later for the same slot
            simulated_worker2 = datetime(2026, 11, 6, 10, 2, 10, tzinfo=IST_TZ)
            due_worker2 = ReminderSchedulerService.get_due_slots(simulated_worker2)
            # Slot is already marked COMPLETED, so get_due_slots reports 0
            assert len(due_worker2) == 0

            # If worker 2 directly tries to process that slot key
            res2 = ReminderSchedulerService.process_scheduled_reminders(
                target_slot="Friday:10:00",
                trigger_source="worker_2",
                reference_dt=simulated_worker2,
            )
            # Must detect already completed and skip without sending duplicate
            assert res2.get("already_completed") is True
            assert mock_send.call_count == 1  # Still exactly 1, no duplicate sent

    def test_failed_jobs_recorded_correctly(self, db, test_setup):
        """8. Verifies that delivery failures are captured in ScheduledSlotExecution and EmailDeliveryRecord."""
        config = EmailConfiguration.get_solo()
        config.reminder_schedule = {
            "Saturday": ["09:00"],
        }
        config.save()

        simulated_sat = datetime(2026, 11, 7, 9, 1, tzinfo=IST_TZ)

        with patch.object(SMTPService, "send_html_email") as mock_send:
            # Simulate SMTP failure
            mock_send.return_value = (
                False,
                EmailDeliveryRecord.objects.create(
                    recipient_email="vikram.aditya@pratap.co.in",
                    subject="Mocked Reminder",
                    status=EmailDeliveryRecord.Status.FAILED,
                    error_message="SMTP Authentication Timeout",
                    notification_type=EmailDeliveryRecord.NotificationType.TASK_REMINDER,
                ),
            )

            res = ReminderSchedulerService.process_due_schedules(simulated_sat, trigger_source="test_fail")
            assert res["due_slots_count"] == 1

            exec_record = ScheduledSlotExecution.objects.filter(slot_key="2026-W45:Saturday:09:00").first()
            assert exec_record is not None
            assert exec_record.status == ScheduledSlotExecution.Status.FAILED
            assert exec_record.failed_count == 1

    def test_application_restart_resilience(self, db, test_setup):
        """
        10. Verifies that an application restart preserves state and resumes scheduling accurately.
        """
        config = EmailConfiguration.get_solo()
        config.reminder_schedule = {
            "Friday": ["10:00"],
            "Saturday": ["09:00"],
        }
        config.save()

        # Simulate Friday slot already completed before server restarted
        ScheduledSlotExecution.objects.create(
            slot_key="2026-W45:Friday:10:00",
            status=ScheduledSlotExecution.Status.COMPLETED,
            sent_count=1,
            completed_at=timezone.now(),
        )

        # Server restarts on Saturday Nov 7, 2026 at 09:05 AM IST
        simulated_restart = datetime(2026, 11, 7, 9, 5, tzinfo=IST_TZ)

        with patch.object(SMTPService, "send_html_email") as mock_send:
            mock_send.return_value = (
                True,
                EmailDeliveryRecord.objects.create(
                    recipient_email="vikram.aditya@pratap.co.in",
                    subject="Mocked Saturday Reminder",
                    status=EmailDeliveryRecord.Status.SENT,
                    notification_type=EmailDeliveryRecord.NotificationType.TASK_REMINDER,
                ),
            )

            # Friday slot is NOT re-sent; Saturday slot IS detected and executed
            due = ReminderSchedulerService.get_due_slots(simulated_restart)
            assert len(due) == 1
            assert due[0]["slot_label"] == "Saturday:09:00"

            res = ReminderSchedulerService.process_due_schedules(simulated_restart, trigger_source="restart_daemon")
            assert res["due_slots_count"] == 1
            assert mock_send.call_count == 1

    def test_scheduler_daemon_start_and_stop(self):
        """Verifies that ScheduledReminderDaemon starts and stops cleanly."""
        assert not ScheduledReminderDaemon.is_running()

        ScheduledReminderDaemon.start(poll_interval_seconds=1)
        assert ScheduledReminderDaemon.is_running()

        ScheduledReminderDaemon.stop()
        assert not ScheduledReminderDaemon.is_running()

    def test_schedule_overview_diagnostics(self, db):
        """Verifies that get_schedule_overview_dto provides clean diagnostic metadata."""
        config = EmailConfiguration.get_solo()
        config.reminder_schedule = {
            "Friday": ["10:00"],
            "Sunday": ["17:00"],
        }
        config.save()

        ScheduledSlotExecution.objects.create(
            slot_key="2026-W44:Friday:10:00",
            status=ScheduledSlotExecution.Status.COMPLETED,
            sent_count=3,
            triggered_by="in_process_daemon",
            completed_at=timezone.now(),
        )

        dto = get_schedule_overview_dto()

        assert dto["timezone"] == "Asia/Kolkata"
        assert dto["scheduler_status"] == "ACTIVE"
        assert dto["next_execution_time"] is not None
        assert dto["next_execution_slot"] is not None
        assert dto["last_execution"] is not None
        assert dto["last_execution"]["slot_key"] == "2026-W44:Friday:10:00"
        assert dto["last_execution"]["status"] == "COMPLETED"
        assert dto["last_execution"]["sent_count"] == 3


@pytest.mark.django_db
class TestPendingDocumentReviewExclusion:
    """
    Verifies that tasks whose documents/evidence are currently Pending Review
    are strictly excluded from all automated reminder email jobs while preserving
    all other eligible tasks, owners, and configured schedules.
    Uses mocked SMTP transport ONLY — zero real emails are ever triggered.
    """

    def _mock_send_factory(self):
        def _side_effect(**kwargs):
            rec = EmailDeliveryRecord.objects.create(
                recipient_email=kwargs.get("recipient_email", "owner@pratap.co.in"),
                subject=kwargs.get("subject", "Mocked Reminder"),
                status=EmailDeliveryRecord.Status.SENT,
                notification_type=EmailDeliveryRecord.NotificationType.TASK_REMINDER,
                idempotency_key=kwargs.get("idempotency_key"),
            )
            return True, rec
        return _side_effect

    def test_1_pending_review_task_excluded_from_automated_emails(self, db, test_setup, settings, tmp_path):
        """1. A task with Pending Review documents is excluded from automated reminders."""
        settings.MEDIA_ROOT = str(tmp_path)
        owner = test_setup["owner"]
        task1 = test_setup["task1"]
        task2 = test_setup["task2"]

        # Submit evidence on task1 -> status becomes Pending Review
        pdf = SimpleUploadedFile("proof1.pdf", b"%PDF-1.4 mock evidence", content_type="application/pdf")
        GovernanceEvidenceService.submit_evidence(
            action_point=task1,
            uploaded_file=pdf,
            title="Transformer Inspection Report",
            description="Uploaded for manager review",
            user=owner,
        )
        task1.refresh_from_db()
        assert task1.evidence_status == GovernanceActionPoint.EvidenceStatus.PENDING_REVIEW

        eligible = ReminderSchedulerService.get_eligible_unclosed_tasks()
        eligible_ids = [t.action_id for t in eligible]
        assert task1.action_id not in eligible_ids
        assert task2.action_id in eligible_ids

        # Also check diagnostic overview excludes pending review task
        dto = get_schedule_overview_dto()
        assert dto["eligible_unclosed_tasks"] == 1

    def test_2_owner_with_three_tasks_one_pending_review_gets_only_other_two(self, db, test_setup, settings, tmp_path):
        """2. An owner with three tasks, one pending review, receives an email with ONLY the other two."""
        settings.MEDIA_ROOT = str(tmp_path)
        circle = test_setup["circle"]
        owner = test_setup["owner"]
        task1 = test_setup["task1"]
        task2 = test_setup["task2"]

        task3 = GovernanceActionPoint.objects.create(
            action_id="ACT-PB-803",
            circle=circle,
            owner=owner,
            action_point="Calibrate substation protection relays",
            status=GovernanceActionPoint.Status.OPEN,
            priority=GovernanceActionPoint.Priority.HIGH,
            target_closure_date=timezone.localdate() + timedelta(days=3),
            current_target_date=timezone.localdate() + timedelta(days=3),
        )

        # Put task2 into Pending Review
        pdf = SimpleUploadedFile("battery_proof.pdf", b"%PDF-1.4 battery proof", content_type="application/pdf")
        GovernanceEvidenceService.submit_evidence(
            action_point=task2,
            uploaded_file=pdf,
            title="Battery Bank Upgrade Proof",
            description="Pending verification",
            user=owner,
        )

        config = EmailConfiguration.get_solo()
        config.reminder_schedule = {"Friday": ["10:00"]}
        config.save()

        simulated_due = datetime(2026, 11, 6, 10, 1, tzinfo=IST_TZ)

        with patch.object(SMTPService, "send_html_email", side_effect=self._mock_send_factory()) as mock_send:
            res = ReminderSchedulerService.process_due_schedules(simulated_due, trigger_source="auto_test")
            assert res["success"] is True
            assert res["due_slots_count"] == 1

            # Exactly 1 consolidated email sent, containing only task1 and task3
            assert mock_send.call_count == 1
            call_kwargs = mock_send.call_args[1]
            assert call_kwargs["recipient_email"] == owner.email
            assert task1.action_id in call_kwargs["action_id"]
            assert task3.action_id in call_kwargs["action_id"]
            assert task2.action_id not in call_kwargs["action_id"]
            assert task2.action_id not in call_kwargs["html_content"]
            assert task2.action_id not in call_kwargs["plain_text"]
            assert task2.action_point not in call_kwargs["html_content"]
            assert "Total Tasks:    2" in call_kwargs["plain_text"]

    def test_3_owner_with_all_tasks_pending_review_receives_no_email(self, db, test_setup, settings, tmp_path):
        """3. An owner whose all tasks are pending review receives no automated reminder."""
        settings.MEDIA_ROOT = str(tmp_path)
        owner = test_setup["owner"]
        task1 = test_setup["task1"]
        task2 = test_setup["task2"]

        for idx, t in enumerate([task1, task2], start=1):
            GovernanceEvidenceService.submit_evidence(
                action_point=t,
                uploaded_file=SimpleUploadedFile(f"doc_{idx}.pdf", b"pdf bytes", content_type="application/pdf"),
                title=f"Document {idx}",
                description="Submitted",
                user=owner,
            )

        config = EmailConfiguration.get_solo()
        config.reminder_schedule = {"Friday": ["10:00"]}
        config.save()
        simulated_due = datetime(2026, 11, 6, 10, 2, tzinfo=IST_TZ)

        with patch.object(SMTPService, "send_html_email", side_effect=self._mock_send_factory()) as mock_send:
            res = ReminderSchedulerService.process_due_schedules(simulated_due, trigger_source="auto_test")
            assert res["success"] is True
            assert mock_send.call_count == 0
            assert res["processed_slots"][0]["result"]["sent_count"] == 0

    def test_4_and_5_review_completion_accepted_and_rework_follow_existing_rules(self, db, test_setup, settings, tmp_path):
        """
        4 & 5. Once document review completes:
        - Accepted while still unclosed -> eligible again under existing reminder rules.
        - Rework Required -> follows existing workflow rules (not treated as closed/approved, eligible for reminders).
        - Resubmission back to Pending Review -> excluded again.
        """
        settings.MEDIA_ROOT = str(tmp_path)
        admin = test_setup["admin"]
        owner = test_setup["owner"]
        task1 = test_setup["task1"]
        task2 = test_setup["task2"]

        ev1 = GovernanceEvidenceService.submit_evidence(
            action_point=task1,
            uploaded_file=SimpleUploadedFile("t1_v1.pdf", b"t1 bytes", content_type="application/pdf"),
            title="Task 1 Doc",
            description="Initial",
            user=owner,
        )
        ev2 = GovernanceEvidenceService.submit_evidence(
            action_point=task2,
            uploaded_file=SimpleUploadedFile("t2_v1.pdf", b"t2 bytes", content_type="application/pdf"),
            title="Task 2 Doc",
            description="Initial",
            user=owner,
        )

        # While both are Pending Review -> neither is eligible
        assert ReminderSchedulerService.get_eligible_unclosed_tasks() == []

        # Complete reviews: task1 -> Accepted (still WIP, not Closed), task2 -> Rework Required
        GovernanceEvidenceService.review_evidence(ev1, "Accepted", "Verified doc", admin)
        GovernanceEvidenceService.review_evidence(ev2, "Rework Required", "Need updated scan", admin)

        task1.refresh_from_db()
        task2.refresh_from_db()
        assert task1.status != GovernanceActionPoint.Status.CLOSED
        assert task1.evidence_status == GovernanceActionPoint.EvidenceStatus.ACCEPTED
        assert task2.status != GovernanceActionPoint.Status.CLOSED
        assert task2.evidence_status == GovernanceActionPoint.EvidenceStatus.REWORK_REQUIRED

        # Both are unclosed and no longer Pending Review -> eligible in next scheduled run
        config = EmailConfiguration.get_solo()
        config.reminder_schedule = {"Saturday": ["09:00", "17:00"]}
        config.save()
        sat_morning = datetime(2026, 11, 7, 9, 1, tzinfo=IST_TZ)

        with patch.object(SMTPService, "send_html_email", side_effect=self._mock_send_factory()) as mock_send:
            res = ReminderSchedulerService.process_due_schedules(sat_morning, trigger_source="auto_test")
            assert res["due_slots_count"] == 1
            assert mock_send.call_count == 1
            kwargs = mock_send.call_args[1]
            assert task1.action_id in kwargs["action_id"]
            assert task2.action_id in kwargs["action_id"]

        # Owner resubmits task2 -> becomes Pending Review again; task1 is closed -> neither eligible
        GovernanceEvidenceService.submit_evidence(
            action_point=task2,
            uploaded_file=SimpleUploadedFile("t2_v2.pdf", b"t2 v2 bytes", content_type="application/pdf"),
            title="Task 2 Resubmission",
            description="Fixed scan",
            user=owner,
        )
        task1.status = GovernanceActionPoint.Status.CLOSED
        task1.actual_closure_date = timezone.localdate()
        task1.save()

        sat_evening = datetime(2026, 11, 7, 17, 1, tzinfo=IST_TZ)
        with patch.object(SMTPService, "send_html_email", side_effect=self._mock_send_factory()) as mock_send:
            res2 = ReminderSchedulerService.process_due_schedules(sat_evening, trigger_source="auto_test")
            assert res2["due_slots_count"] == 1
            assert mock_send.call_count == 0

    def test_6_other_owners_and_eligible_tasks_unaffected(self, db, test_setup, settings, tmp_path):
        """6. When Owner A has all tasks Pending Review, Owner B continues receiving reminders normally."""
        settings.MEDIA_ROOT = str(tmp_path)
        circle = test_setup["circle"]
        owner_a = test_setup["owner"]
        task1 = test_setup["task1"]
        task2 = test_setup["task2"]

        # Put all of Owner A's tasks into Pending Review
        for idx, t in enumerate([task1, task2], start=1):
            GovernanceEvidenceService.submit_evidence(
                action_point=t,
                uploaded_file=SimpleUploadedFile(f"owner_a_{idx}.pdf", b"data", content_type="application/pdf"),
                title=f"Owner A Proof {idx}",
                description="Reviewing",
                user=owner_a,
            )

        owner_b = User.objects.create_user(
            username="meera_nair",
            email="meera.nair@pratap.co.in",
            first_name="Meera",
            last_name="Nair",
            role=User.Role.ACTION_OWNER,
            circle=circle,
        )
        task_b = GovernanceActionPoint.objects.create(
            action_id="ACT-PB-901",
            circle=circle,
            owner=owner_b,
            action_point="Submit monthly compliance checklist",
            status=GovernanceActionPoint.Status.OPEN,
            priority=GovernanceActionPoint.Priority.HIGH,
            target_closure_date=timezone.localdate() + timedelta(days=2),
            current_target_date=timezone.localdate() + timedelta(days=2),
        )

        config = EmailConfiguration.get_solo()
        config.reminder_schedule = {"Sunday": ["09:00"]}
        config.save()
        sun_due = datetime(2026, 11, 8, 9, 1, tzinfo=IST_TZ)

        with patch.object(SMTPService, "send_html_email", side_effect=self._mock_send_factory()) as mock_send:
            res = ReminderSchedulerService.process_due_schedules(sun_due, trigger_source="auto_test")
            assert res["due_slots_count"] == 1
            assert mock_send.call_count == 1
            kwargs = mock_send.call_args[1]
            assert kwargs["recipient_email"] == "meera.nair@pratap.co.in"
            assert task_b.action_id in kwargs["action_id"]

    def test_7_latest_evidence_pending_review_and_superseded_versions(self, db, test_setup, settings, tmp_path):
        """
        7. Verifies edge cases:
        - Direct GovernanceEvidence row with Pending Review excludes task even if task.evidence_status wasn't synced.
        - Superseded old v1 Pending Review does NOT block when latest v2 was reviewed Accepted.
        - Existing default schedule slots & Celery task invocation remain unchanged.
        """
        settings.MEDIA_ROOT = str(tmp_path)
        admin = test_setup["admin"]
        owner = test_setup["owner"]
        task1 = test_setup["task1"]
        task2 = test_setup["task2"]

        # Direct DB Pending Review row on task1 (without updating task1.evidence_status)
        GovernanceEvidence.objects.create(
            action_point=task1,
            version=1,
            title="Direct Evidence Row",
            file=SimpleUploadedFile("direct.pdf", b"data", content_type="application/pdf"),
            file_name="direct.pdf",
            file_size=4,
            submitted_by=owner,
            status=GovernanceEvidence.Status.PENDING_REVIEW,
        )

        # Superseded v1 (left Pending Review) + v2 (reviewed Accepted) on task2
        GovernanceEvidenceService.submit_evidence(
            action_point=task2,
            uploaded_file=SimpleUploadedFile("v1.pdf", b"v1", content_type="application/pdf"),
            title="V1",
            description="v1",
            user=owner,
        )
        ev2 = GovernanceEvidenceService.submit_evidence(
            action_point=task2,
            uploaded_file=SimpleUploadedFile("v2.pdf", b"v2", content_type="application/pdf"),
            title="V2",
            description="v2",
            user=owner,
        )
        GovernanceEvidenceService.review_evidence(ev2, "Accepted", "Latest version accepted", admin)

        eligible_ids = [t.action_id for t in ReminderSchedulerService.get_eligible_unclosed_tasks()]
        assert task1.action_id not in eligible_ids
        assert task2.action_id in eligible_ids

        # Verify default schedule slots remain completely unchanged
        assert EmailConfiguration.DEFAULT_REMINDER_SCHEDULE == {
            "Friday": ["10:00"],
            "Saturday": ["09:00", "17:00"],
            "Sunday": ["09:00", "13:00", "17:00"],
        }

        # Verify Celery task path also excludes Pending Review tasks cleanly
        from apps.notifications.tasks.tasks import process_scheduled_reminders_task
        with patch.object(SMTPService, "send_html_email", side_effect=self._mock_send_factory()) as mock_send:
            result = process_scheduled_reminders_task(target_slot="Friday:10:00", force=True)
            assert result["success"] is True
            assert mock_send.call_count == 1
            assert mock_send.call_args[1]["action_id"] == task2.action_id


