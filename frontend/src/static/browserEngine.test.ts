import { describe, expect, it, vi } from "vitest";
import { TOOLS } from "../tools/registry";
import { runStaticJob, staticGetRecentJobs, staticUploadFile } from "./browserEngine";

if (!URL.createObjectURL) {
  URL.createObjectURL = vi.fn(() => "blob:mock-url");
}

describe("static browserEngine and registry", () => {
  it("exposes 40 browser-capable tools including pdf_to_txt, json_to_csv, and compress", () => {
    const browserCapable = TOOLS.filter((t) => !t.serverOnly);
    expect(browserCapable.length).toBe(40);
    for (const id of ["pdf_to_txt", "json_to_csv", "jpg_to_png", "compress", "watermark", "txt_to_pdf"]) {
      const tool = TOOLS.find((t) => t.id === id);
      expect(tool).toBeDefined();
      expect(tool?.serverOnly).toBeFalsy();
    }
  });

  it("runs json_to_csv and txt_to_pdf locally and persists to recent jobs", async () => {
    const jsonFile = new File([JSON.stringify([{ name: "Alice", score: 95 }])], "data.json", {
      type: "application/json",
    });
    const up = await staticUploadFile(jsonFile);
    const job = await runStaticJob("json_to_csv", [up.id], {}, () => {});
    expect(job.message).toBe("Done");
    expect(job.status).toBe("done");
    expect(job.result_name).toBe("converted.csv");

    const txtFile = new File(["Hello Browser PDF"], "note.txt", { type: "text/plain" });
    const upTxt = await staticUploadFile(txtFile);
    const pdfJob = await runStaticJob("txt_to_pdf", [upTxt.id], {}, () => {});
    expect(pdfJob.status).toBe("done");
    expect(pdfJob.result_mime).toBe("application/pdf");

    const recent = await staticGetRecentJobs();
    expect(recent.length).toBeGreaterThanOrEqual(2);
  });
});

// jsdom's Blob lacks arrayBuffer(); real browsers have it
if (!Blob.prototype.arrayBuffer) {
  Blob.prototype.arrayBuffer = function (this: Blob) {
    return new Promise<ArrayBuffer>((resolve, reject) => {
      const r = new FileReader();
      r.onload = () => resolve(r.result as ArrayBuffer);
      r.onerror = () => reject(r.error);
      r.readAsArrayBuffer(this);
    });
  };
}

describe("static Edit PDF", () => {
  it("adds typed text (Add text / Replace Area), not only shapes", async () => {
    const { PDFDocument } = await import("pdf-lib");
    const src = await PDFDocument.create();
    src.addPage([600, 800]);
    const up = await staticUploadFile(new File([new Uint8Array(await src.save())], "a.pdf", { type: "application/pdf" }));
    const edit = { page: 1, old_text: "", new_text: "HELLO\nWORLD", new_x: 0.1, new_y: 0.1, size: 20, color: "#ff0000" };
    const job = await runStaticJob("edit", [up.id], { edits: [edit], items: [{ page: 1, type: "erase", x: 0.1, y: 0.1, width: 0.5, height: 0.1, color: "auto" }] }, () => {});
    expect(job.message).toBe("Done");
    await expect(runStaticJob("edit", [up.id], { edits: [{ ...edit, new_text: "தமிழ்" }] }, () => {})).resolves.toMatchObject({ status: "failed" });
  });
});
