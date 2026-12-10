import { render, screen, fireEvent, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import App from "./App";
import { toolsForFiles } from "./components/UniversalDrop";

vi.mock("./api/client", () => ({
  IS_STATIC_MODE: false,
  initSession: vi.fn().mockResolvedValue({ max_file_size_mb: 100, retention_days: 5 }),
  getRecentJobs: vi.fn().mockResolvedValue([]),
  uploadFile: vi.fn(),
  createJob: vi.fn(),
  cancelJob: vi.fn(),
  deleteJob: vi.fn(),
  subscribeJobEvents: vi.fn(),
  fetchPdfTextBlocks: vi.fn(),
  downloadUrl: (id: string) => `/api/files/${id}/download`,
  previewUrl: (id: string) => `/api/files/${id}/preview`,
}));

describe("Cube tools UI", () => {
  it("renders header, category tabs, search, and opens Merge PDF workspace", async () => {
    render(<App />);
    expect(await screen.findByText(/Processed on our company server/i)).toBeInTheDocument();
    const nav = within(screen.getByRole("navigation", { name: "Tool categories" }));
    for (const cat of ["PDF", "Convert", "Office", "Images", "Data", "Media", "Files"]) {
      expect(nav.getByRole("button", { name: new RegExp(`^${cat}\\b`) })).toBeInTheDocument();
    }
    expect(screen.getByRole("region", { name: "Universal drop" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Upscale Image/i })).toBeInTheDocument();

    const search = screen.getByLabelText("Search tools");
    fireEvent.change(search, { target: { value: "edit" } });
    expect(screen.getByRole("button", { name: /Edit PDF/i })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Protect PDF/i })).not.toBeInTheDocument();

    fireEvent.click(nav.getByRole("button", { name: /^Images\b/ }));
    fireEvent.change(search, { target: { value: "merge" } });
    const mergeCard = screen.getByRole("button", { name: /Merge PDF/i });
    expect(mergeCard).toBeInTheDocument();

    fireEvent.click(mergeCard);
    expect(screen.getByRole("heading", { name: "Merge PDF" })).toBeInTheDocument();
    expect(screen.getByText(/Drop files here or click to browse/i)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Options" })).toBeInTheDocument();
  });
});

describe("universal drop", () => {
  const file = (name: string) => new File(["x"], name);
  it("offers only the tools that can open the dropped file", () => {
    const forPdf = toolsForFiles([file("report.pdf")]).map((t) => t.id);
    expect(forPdf).toContain("merge");
    expect(forPdf).toContain("compress");
    expect(forPdf).not.toContain("word_to_pdf");
    expect(toolsForFiles([file("Letter.DOCX")]).map((t) => t.id)).toContain("word_to_pdf");
    const twoPdfs = toolsForFiles([file("a.pdf"), file("b.pdf")]).map((t) => t.id);
    expect(twoPdfs).toContain("merge");
    expect(twoPdfs).not.toContain("split");
    expect(toolsForFiles([file("notes.xyz")])).toEqual([]);
  });
});
