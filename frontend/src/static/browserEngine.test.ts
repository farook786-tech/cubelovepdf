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
