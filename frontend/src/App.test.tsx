import { render, screen, fireEvent } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import App from "./App";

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

describe("Cube tools redesigned light UI", () => {
  it("renders header, category tabs, search, and opens Merge PDF workspace", async () => {
    render(<App />);
    expect(await screen.findByText(/Processed on our company server/i)).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /^All\b/i })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /^Organize & Pages\b/i })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: /^Image tools\b/i })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Upscale Image/i })).toBeInTheDocument();

    const search = screen.getByLabelText("Search tools");
    fireEvent.change(search, { target: { value: "edit" } });
    expect(screen.getByRole("button", { name: /Edit PDF/i })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Protect PDF/i })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("tab", { name: /Image tools/i }));
    fireEvent.change(search, { target: { value: "merge" } });
    const mergeCard = screen.getByRole("button", { name: /Merge PDF/i });
    expect(mergeCard).toBeInTheDocument();

    fireEvent.click(mergeCard);
    expect(screen.getByRole("heading", { name: "Merge PDF" })).toBeInTheDocument();
    expect(screen.getByText(/Drop files here or click to browse/i)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Options" })).toBeInTheDocument();
  });
});
