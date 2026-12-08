import { render, screen, fireEvent } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import App from "./App";

vi.mock("./api/client", () => ({
  initSession: vi.fn().mockResolvedValue({ max_file_size_mb: 100, retention_days: 5 }),
  getRecentJobs: vi.fn().mockResolvedValue([]),
  uploadFile: vi.fn(),
  createJob: vi.fn(),
  cancelJob: vi.fn(),
  deleteJob: vi.fn(),
  subscribeJobEvents: vi.fn(),
  downloadUrl: (id: string) => `/api/files/${id}/download`,
  previewUrl: (id: string) => `/api/files/${id}/preview`,
}));

describe("cubelovepdf home & tool flow", () => {
  it("renders tool grid, search, and server processing notice", async () => {
    render(<App />);
    expect(await screen.findByText(/processed on our company server/i)).toBeInTheDocument();
    expect(screen.getByText("Merge PDF")).toBeInTheDocument();
    expect(screen.getByText("Redact PDF")).toBeInTheDocument();

    const search = screen.getByLabelText("Search tools");
    fireEvent.change(search, { target: { value: "merge" } });
    expect(screen.getByText("Merge PDF")).toBeInTheDocument();
    expect(screen.queryByText("Redact PDF")).not.toBeInTheDocument();
  });
});
