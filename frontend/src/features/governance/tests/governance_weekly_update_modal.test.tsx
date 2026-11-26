import React from "react";
import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, waitFor, cleanup } from "@testing-library/react";
import "@testing-library/jest-dom";

import { GovernanceWeeklyUpdateModal } from "../components/GovernanceWeeklyUpdateModal";
import { governanceService } from "../api/governanceService";
import { GovernanceActionPoint } from "../types/governance.types";

const mockAuthValue = {
  user: {
    id: 1,
    username: "owner_test",
    name: "Test Owner",
    email: "owner@mapar.test",
    role: "ACTION_OWNER",
  },
  isAuthenticated: true,
  isLoading: false,
};

vi.mock("../../auth", () => ({
  useAuth: () => mockAuthValue,
}));

describe("GovernanceWeeklyUpdateModal Mandatory Action Taken Validation", () => {
  const baseOpenAction: GovernanceActionPoint = {
    id: 42,
    action_id: "ACT-00042",
    circle: { id: 1, name: "Rajasthan Circle", code: "RAJ", region: "North" },
    function_area: "Operations",
    action_point: "Calibrate transformer oil sensors",
    key_deliverable: "Signed calibration log",
    owner: { id: 1, username: "owner_test", full_name: "Test Owner", email: "owner@mapar.test", role: "ACTION_OWNER" },
    owner_name_override: "Test Owner",
    raised_date: "2026-10-01",
    target_closure_date: "2026-11-30",
    current_target_date: "2026-11-30",
    status: "Open",
    priority: "High",
    evidence_required: true,
    evidence_status: "Not Submitted",
    evidence_items: [],
    revision_count: 0,
    ageing_days: 10,
    ageing_bucket: "8-15 Days",
    weeks_in_review: 2,
    last_update: "",
    is_overdue: false,
    is_escalated: false,
    current_progress_percent: 20,
    created_at: "2026-10-01",
    updated_at: "2026-10-10",
  };

  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(governanceService, "getWeeklyUpdates").mockResolvedValue([]);
  });

  afterEach(() => {
    cleanup();
  });

  it("displays visible red asterisk beside Action taken / progress achieved", () => {
    render(
      <GovernanceWeeklyUpdateModal
        open={true}
        action={baseOpenAction}
        onClose={vi.fn()}
        onSubmit={vi.fn().mockResolvedValue(undefined)}
      />
    );

    const label = screen.getByText(/Action taken \/ progress achieved/i);
    expect(label).toBeInTheDocument();
    const asterisk = screen.getByText("*");
    expect(asterisk).toBeInTheDocument();
  });

  it.each(["In Progress", "On Hold", "Closed"] as const)(
    "blocks %s status change from Open when Action taken / progress achieved is empty or spaces only, preserves inputs, and clears error on valid input",
    async (statusButtonLabel) => {
      const handleSubmit = vi.fn().mockResolvedValue(undefined);
      const handleRequireEvidence = vi.fn();
      const handleClose = vi.fn();

      render(
        <GovernanceWeeklyUpdateModal
          open={true}
          action={baseOpenAction}
          onClose={handleClose}
          onSubmit={handleSubmit}
          onRequireEvidence={handleRequireEvidence}
        />
      );

      // Fill optional fields so we can verify they are preserved when validation fails
      const nextStepInput = screen.getByPlaceholderText(
        "What remains to be done, by whom, and by when?"
      ) as HTMLTextAreaElement;
      fireEvent.change(nextStepInput, { target: { value: "Verify backup unit by Friday" } });

      // Change status
      fireEvent.click(screen.getByRole("button", { name: statusButtonLabel }));

      // 1. Submit with empty field
      fireEvent.click(screen.getByRole("button", { name: /Save update/i }));

      const expectedError =
        "Please enter Action taken / progress achieved before changing the task status.";
      expect(await screen.findByText(expectedError)).toBeInTheDocument();

      const actionTakenField = screen.getByLabelText(/Action taken \/ progress achieved/i);
      expect(actionTakenField).toHaveAttribute("aria-invalid", "true");
      expect(handleSubmit).not.toHaveBeenCalled();
      expect(handleRequireEvidence).not.toHaveBeenCalled();
      expect(handleClose).not.toHaveBeenCalled();
      expect(nextStepInput.value).toBe("Verify backup unit by Friday");

      // 2. Enter only spaces -> error remains and submission is still blocked
      fireEvent.change(actionTakenField, { target: { value: "     " } });
      fireEvent.click(screen.getByRole("button", { name: /Save update/i }));

      expect(screen.getByText(expectedError)).toBeInTheDocument();
      expect(actionTakenField).toHaveAttribute("aria-invalid", "true");
      expect(handleSubmit).not.toHaveBeenCalled();
      expect(nextStepInput.value).toBe("Verify backup unit by Friday");

      // 3. Enter meaningful information -> error and highlight clear immediately
      fireEvent.change(actionTakenField, {
        target: { value: "Completed oil sensor calibration for Unit A." },
      });
      expect(screen.queryByText(expectedError)).not.toBeInTheDocument();
      expect(actionTakenField).toHaveAttribute("aria-invalid", "false");

      // 4. Submit now succeeds (or triggers existing evidence gate cleanly for Closed)
      fireEvent.click(screen.getByRole("button", { name: /Save update/i }));
      await waitFor(() => {
        if (statusButtonLabel === "Closed") {
          expect(handleRequireEvidence).toHaveBeenCalledWith(baseOpenAction);
        } else {
          expect(handleSubmit).toHaveBeenCalledWith(
            baseOpenAction.id,
            expect.objectContaining({
              work_completed: "Completed oil sensor calibration for Unit A.",
              next_week_plan: "Verify backup unit by Friday",
              status: "WIP",
            })
          );
        }
      });
    }
  );

  it("blocks changing status back to Open from WIP when Action taken / progress achieved is blank and succeeds once entered", async () => {
    const wipAction: GovernanceActionPoint = {
      ...baseOpenAction,
      status: "WIP",
      evidence_required: false,
    };
    const handleSubmit = vi.fn().mockResolvedValue(undefined);

    render(
      <GovernanceWeeklyUpdateModal
        open={true}
        action={wipAction}
        onClose={vi.fn()}
        onSubmit={handleSubmit}
      />
    );

    fireEvent.click(screen.getByRole("button", { name: "Open" }));
    fireEvent.click(screen.getByRole("button", { name: /Save update/i }));

    const expectedError =
      "Please enter Action taken / progress achieved before changing the task status.";
    expect(await screen.findByText(expectedError)).toBeInTheDocument();
    expect(handleSubmit).not.toHaveBeenCalled();

    const actionTakenField = screen.getByLabelText(/Action taken \/ progress achieved/i);
    fireEvent.change(actionTakenField, {
      target: { value: "Reopened after supplemental inspection." },
    });
    expect(screen.queryByText(expectedError)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Save update/i }));
    await waitFor(() => {
      expect(handleSubmit).toHaveBeenCalledWith(
        wipAction.id,
        expect.objectContaining({
          status: "Open",
          work_completed: "Reopened after supplemental inspection.",
        })
      );
    });
  });
});
