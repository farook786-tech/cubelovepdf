import React, { useState } from "react";
import { previewUrl } from "../api/client";
import { formatBytes } from "./DropZone";

interface ComparisonSliderProps {
  beforeFileId: string;
  afterFileId: string;
  beforeWidth?: number;
  beforeHeight?: number;
  afterWidth?: number;
  afterHeight?: number;
  beforeBytes?: number;
  afterBytes?: number;
}

export const ComparisonSlider: React.FC<ComparisonSliderProps> = ({
  beforeFileId,
  afterFileId,
  beforeWidth,
  beforeHeight,
  afterWidth,
  afterHeight,
  beforeBytes,
  afterBytes,
}) => {
  const [split, setSplit] = useState(50);

  return (
    <div style={{ marginTop: 20 }}>
      <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", gap: 8, marginBottom: 8 }}>
        <strong style={{ fontSize: "0.94rem" }}>Before / After Comparison</strong>
        <span style={{ fontSize: "0.84rem", color: "var(--text-secondary)" }}>
          {beforeWidth && beforeHeight && afterWidth && afterHeight
            ? `${beforeWidth}×${beforeHeight} → ${afterWidth}×${afterHeight} px`
            : ""}
          {typeof beforeBytes === "number" && typeof afterBytes === "number"
            ? ` · ${formatBytes(beforeBytes)} → ${formatBytes(afterBytes)}`
            : ""}
        </span>
      </div>

      <div
        style={{
          position: "relative",
          width: "100%",
          maxHeight: 460,
          overflow: "hidden",
          borderRadius: "var(--radius-md)",
          border: "1px solid var(--border-strong)",
          background: "var(--surface-muted)",
          userSelect: "none",
        }}
      >
        <img
          src={previewUrl(afterFileId)}
          alt="Upscaled result"
          style={{ display: "block", width: "100%", maxHeight: 460, objectFit: "contain" }}
        />
        <img
          src={previewUrl(beforeFileId)}
          alt="Original image"
          style={{
            position: "absolute",
            inset: 0,
            width: "100%",
            height: "100%",
            objectFit: "contain",
            clipPath: `inset(0 ${100 - split}% 0 0)`,
          }}
        />
        <div
          aria-hidden="true"
          style={{
            position: "absolute",
            top: 0,
            bottom: 0,
            left: `${split}%`,
            width: 2,
            background: "var(--accent)",
            boxShadow: "0 0 6px rgba(0,0,0,0.25)",
          }}
        />
        <span
          style={{
            position: "absolute",
            top: 10,
            left: 10,
            background: "rgba(15,23,42,0.75)",
            color: "#fff",
            fontSize: "0.75rem",
            padding: "2px 8px",
            borderRadius: 999,
          }}
        >
          Before
        </span>
        <span
          style={{
            position: "absolute",
            top: 10,
            right: 10,
            background: "var(--accent)",
            color: "#fff",
            fontSize: "0.75rem",
            padding: "2px 8px",
            borderRadius: 999,
          }}
        >
          After
        </span>
      </div>

      <label style={{ display: "flex", alignItems: "center", gap: 10, marginTop: 10, fontSize: "0.85rem" }}>
        <span>Compare:</span>
        <input
          type="range"
          min={0}
          max={100}
          value={split}
          aria-label="Before and after comparison slider"
          onChange={(e) => setSplit(Number(e.target.value))}
          style={{ flex: 1 }}
        />
        <span>{split}%</span>
      </label>
    </div>
  );
};
