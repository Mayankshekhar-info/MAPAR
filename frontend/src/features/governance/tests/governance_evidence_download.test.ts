import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { governanceService } from "../api/governanceService";
import { api } from "../../../services/api";

describe("governanceService.downloadEvidence", () => {
  const originalCreateObjectURL = window.URL.createObjectURL;
  const originalRevokeObjectURL = window.URL.revokeObjectURL;

  beforeEach(() => {
    vi.restoreAllMocks();
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    window.URL.createObjectURL = originalCreateObjectURL;
    window.URL.revokeObjectURL = originalRevokeObjectURL;
  });

  it("preserves MIME type, filename, and defers revokeObjectURL until after click", async () => {
    const pdfBlob = new Blob(["%PDF-1.4\nvalid"], { type: "application/pdf" });
    const getSpy = vi.spyOn(api, "get").mockResolvedValue({
      data: pdfBlob,
      headers: {
        "content-type": "application/pdf",
        "content-disposition": 'attachment; filename="review_proof_v1.pdf"',
      },
    } as any);

    const createUrlSpy = vi.fn().mockReturnValue("blob:http://localhost/evidence-1");
    const revokeUrlSpy = vi.fn();
    window.URL.createObjectURL = createUrlSpy;
    window.URL.revokeObjectURL = revokeUrlSpy;

    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});

    await governanceService.downloadEvidence(15, "review_proof_v1.pdf");

    expect(getSpy).toHaveBeenCalledWith(
      "/governance/evidence/15/download/",
      expect.objectContaining({ responseType: "blob" })
    );
    const createdBlob = createUrlSpy.mock.calls[0][0] as Blob;
    expect(createdBlob.type).toBe("application/pdf");
    expect(createdBlob.size).toBe(pdfBlob.size);
    expect(clickSpy).toHaveBeenCalledTimes(1);

    // Must NOT revoke synchronously right after click (would abort browser download)
    expect(revokeUrlSpy).not.toHaveBeenCalled();

    vi.advanceTimersByTime(60000);
    expect(revokeUrlSpy).toHaveBeenCalledWith("blob:http://localhost/evidence-1");
  });

  it("extracts readable backend error message from Blob error responses", async () => {
    const errPayload = JSON.stringify({
      success: false,
      errors: "Evidence file 'missing.pdf' could not be located in centralized storage.",
    });
    const errorBlob = {
      text: vi.fn().mockResolvedValue(errPayload),
    };
    Object.setPrototypeOf(errorBlob, Blob.prototype);

    vi.spyOn(api, "get").mockRejectedValue({
      response: {
        status: 404,
        data: errorBlob,
      },
    });

    await expect(governanceService.downloadEvidence(99, "missing.pdf")).rejects.toThrow(
      "Evidence file 'missing.pdf' could not be located in centralized storage."
    );
  });

  it("rejects unexpected JSON or HTML payloads returned with HTTP 200", async () => {
    const jsonBlob = {
      type: "application/json",
      text: vi.fn().mockResolvedValue(JSON.stringify({ errors: "Session expired" })),
    };
    Object.setPrototypeOf(jsonBlob, Blob.prototype);

    vi.spyOn(api, "get").mockResolvedValue({
      data: jsonBlob,
      headers: { "content-type": "application/json" },
    } as any);

    await expect(governanceService.downloadEvidence(12, "report.pdf")).rejects.toThrow("Session expired");
  });
});
