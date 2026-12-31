import {
  ButtonItem,
  PanelSection,
  PanelSectionRow,
  ProgressBarWithInfo,
} from "@decky/ui";
import { useState } from "react";
import { clearUpdateResult, testControllerRumble } from "../api";
import type { RumbleTestResult, UpdateState } from "../types";

interface UpdateFlowProps {
  updateState: UpdateState;
  activePidHex?: string;
  onCleared: (nextState: UpdateState) => void;
}

export function UpdateFlow({ updateState, activePidHex, onCleared }: UpdateFlowProps) {
  const [testingRumble, setTestingRumble] = useState(false);
  const [rumbleResult, setRumbleResult] = useState<RumbleTestResult | null>(null);

  const hasResult = !updateState.active && updateState.last_result !== null;
  if (!updateState.active && !hasResult) {
    return null;
  }

  const handleRumbleTest = async () => {
    setTestingRumble(true);
    setRumbleResult(null);
    try {
      const res = await testControllerRumble(activePidHex);
      setRumbleResult(res);
    } catch (err) {
      setRumbleResult({ ok: false, error: String(err) });
    } finally {
      setTestingRumble(false);
    }
  };

  const handleDismiss = async () => {
    setRumbleResult(null);
    const cleared = await clearUpdateResult();
    onCleared(cleared);
  };

  if (updateState.active) {
    return (
      <PanelSection title={updateState.dry_run ? "Firmware Dry Run" : "Updating Firmware"}>
        <PanelSectionRow>
          <div
            style={{
              backgroundColor: "rgba(230, 162, 60, 0.16)",
              borderLeft: "3px solid #e6a23c",
              borderRadius: "4px",
              padding: "8px 10px",
              fontSize: "12px",
              fontWeight: 600,
              marginBottom: "8px",
            }}
          >
            {updateState.dry_run
              ? "Dry-run mode active: running safety checks only, nothing will be written."
              : "DO NOT unplug the USB cable or put your Steam Deck to sleep until verified!"}
          </div>
        </PanelSectionRow>
        <PanelSectionRow>
          <ProgressBarWithInfo
            label={`Target ${updateState.target_version ?? ""}`}
            description={updateState.message || updateState.phase}
            nProgress={updateState.percent}
            sOperationText={`${updateState.percent}%`}
          />
        </PanelSectionRow>
      </PanelSection>
    );
  }

  const result = updateState.last_result!;
  const isSuccess = result.ok && result.verified;
  const accent = isSuccess ? "#52c41a" : result.ok ? "#e6a23c" : "#e05252";
  const bg = isSuccess
    ? "rgba(82, 196, 26, 0.14)"
    : result.ok
      ? "rgba(230, 162, 60, 0.14)"
      : "rgba(224, 82, 82, 0.14)";

  return (
    <PanelSection title="Update Verification Result">
      <PanelSectionRow>
        <div
          style={{
            borderLeft: `3px solid ${accent}`,
            backgroundColor: bg,
            borderRadius: "4px",
            padding: "10px",
            fontSize: "12px",
            lineHeight: 1.4,
          }}
        >
          <div style={{ fontWeight: 700, fontSize: "13px", marginBottom: "4px" }}>
            {result.dry_run
              ? result.ok
                ? "Dry Run Passed"
                : "Dry Run Failed"
              : isSuccess
                ? "Firmware Updated & Verified"
                : result.ok
                  ? "Update Finished — Verification Warning"
                  : "Firmware Update Failed"}
          </div>
          <div>{result.summary}</div>

          {!result.dry_run && result.ok && (
            <div style={{ marginTop: "6px", opacity: 0.9 }}>
              <div>Expected version: {result.expected_version}</div>
              <div>Reported after reboot: {result.reported_version ?? "unknown"}</div>
              <div>
                USB check: {result.usb_verified ? "OK" : "Mismatch"} · Exact stage check:{" "}
                {result.exact_verified ? "OK" : "Pending"}
              </div>
              {result.stages && result.stages.length > 0 && (
                <div>
                  Stages:{" "}
                  {result.stages.map((s) => `Part ${s.stage}=${s.version}`).join(", ")}
                </div>
              )}
            </div>
          )}

          {result.fault?.code && (
            <div style={{ marginTop: "6px", opacity: 0.9 }}>
              Fault code: <strong>{result.fault.code}</strong>
            </div>
          )}
          {result.advice && (
            <div style={{ marginTop: "4px", fontStyle: "italic", opacity: 0.9 }}>
              Recovery advice: {result.advice}
            </div>
          )}
          {result.trace_path && (
            <div style={{ marginTop: "4px", fontSize: "11px", opacity: 0.75, wordBreak: "break-all" }}>
              Trace saved: {result.trace_path}
            </div>
          )}
        </div>
      </PanelSectionRow>

      {isSuccess && !result.dry_run && (
        <PanelSectionRow>
          <ButtonItem layout="below" disabled={testingRumble} onClick={handleRumbleTest}>
            {testingRumble ? "Testing Controller..." : "Verify Inputs & Pulse Rumble"}
          </ButtonItem>
        </PanelSectionRow>
      )}

      {rumbleResult && (
        <PanelSectionRow>
          <div style={{ fontSize: "12px", opacity: 0.9, padding: "4px 0" }}>
            {rumbleResult.ok
              ? `Gamepad active (${rumbleResult.name ?? "Xbox Controller"}) · Rumble: ${rumbleResult.rumble_status}`
              : `Controller test failed: ${rumbleResult.error ?? "unknown error"}`}
          </div>
        </PanelSectionRow>
      )}

      <PanelSectionRow>
        <ButtonItem layout="below" onClick={handleDismiss}>
          Dismiss Result
        </ButtonItem>
      </PanelSectionRow>
    </PanelSection>
  );
}
