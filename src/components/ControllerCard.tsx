import {
  ButtonItem,
  ConfirmModal,
  PanelSection,
  PanelSectionRow,
  showModal,
} from "@decky/ui";
import { toaster } from "@decky/api";
import { useState } from "react";
import { checkExactVersion, runSafeCheck, startUpdate } from "../api";
import type {
  AssessmentStatus,
  DetectedController,
  PluginSettings,
  PluginSnapshot,
  SafetyLevel,
} from "../types";
import { IssueList } from "./IssueList";

interface ControllerCardProps {
  controller: DetectedController;
  settings: PluginSettings;
  updateActive: boolean;
  onSnapshot: (snapshot: PluginSnapshot) => void;
}

const STATUS_BADGE: Record<AssessmentStatus, { label: string; color: string }> = {
  up_to_date: { label: "UP TO DATE", color: "#52c41a" },
  update_available: { label: "UPDATE AVAILABLE", color: "#e6a23c" },
  issue_detected: { label: "ISSUE DETECTED", color: "#e05252" },
  unsupported: { label: "UNSUPPORTED", color: "#8c8c8c" },
  unknown: { label: "CHECK NEEDED", color: "#4fa3ff" },
};

const SAFETY_LABEL: Record<SafetyLevel, string> = {
  verified: "Verified model",
  limited: "Tested (upgrade-only)",
  unverified: "Experimental (Safe Check required)",
  unsupported: "Unsupported",
};

export function ControllerCard({
  controller,
  settings,
  updateActive,
  onSnapshot,
}: ControllerCardProps) {
  const [busyAction, setBusyAction] = useState<string | null>(null);

  const { assessment, safe_check: safeCheck } = controller;
  const badge = STATUS_BADGE[assessment.status] || STATUS_BADGE.unknown;
  const latest = assessment.latest_offer;
  const needsSafeCheckFirst =
    controller.safety_level === "limited" || controller.safety_level === "unverified";
  const safeCheckPassed =
    safeCheck?.ok &&
    (safeCheck.verdict === "same_current" || safeCheck.verdict === "same_different");

  const handleExactCheck = async () => {
    setBusyAction("version");
    try {
      const { result, snapshot } = await checkExactVersion(controller.id);
      onSnapshot(snapshot);
      if (result.ok) {
        toaster.toast({
          title: "Exact Firmware Read",
          body: result.unfinished
            ? `Version ${result.version} — WARNING: internal stages disagree (unfinished update).`
            : `${controller.model_name}: firmware ${result.version}`,
        });
      } else {
        toaster.toast({
          title: "Could Not Read Exact Version",
          body: result.error ?? "Check USB connection and permissions.",
        });
      }
    } finally {
      setBusyAction(null);
    }
  };

  const handleSafeCheck = async () => {
    setBusyAction("probe");
    try {
      const { result, snapshot } = await runSafeCheck(controller.id);
      onSnapshot(snapshot);
      if (result.ok) {
        toaster.toast({
          title: "Safe Check Complete",
          body: result.text ?? `Verdict: ${result.verdict}`,
        });
      } else {
        toaster.toast({
          title: "Safe Check Failed",
          body: result.error ?? "Controller did not answer probe.",
        });
      }
    } finally {
      setBusyAction(null);
    }
  };

  const confirmAndFlash = (reinstall: boolean) => {
    if (!latest) return;
    const isDryRun = settings.dry_run_mode;
    const needsAllowUnverified =
      controller.safety_level === "limited" || controller.safety_level === "unverified";

    showModal(
      <ConfirmModal
        strTitle={
          isDryRun
            ? `Dry-Run Firmware Check (${latest.version})`
            : reinstall
              ? `Reinstall Firmware ${latest.version}?`
              : `Update Firmware to ${latest.version}?`
        }
        strDescription={
          isDryRun
            ? `Dry-run mode is enabled. XPadZap will verify the Microsoft firmware file for ${controller.model_name} and check the controller without writing anything.`
            : `${controller.model_name}\nCurrent: ${controller.firmware ?? "unknown"} → Target: ${latest.version}\nModel status: ${SAFETY_LABEL[controller.safety_level]}\n\nWARNING: Do NOT unplug the USB cable or put your Steam Deck to sleep while flashing. The controller will restart automatically and verify its new firmware.`
        }
        strOKButtonText={isDryRun ? "Run Dry-Run" : "Start Firmware Update"}
        strCancelButtonText="Cancel"
        onOK={async () => {
          const res = await startUpdate(
            latest.file,
            latest.version,
            needsAllowUnverified,
            false,
            isDryRun,
            reinstall,
          );
          if (!res.ok) {
            toaster.toast({
              title: "Could Not Start Update",
              body: res.error ?? "Unknown error",
            });
          }
        }}
      />,
    );
  };

  const disableControls = updateActive || busyAction !== null;

  return (
    <PanelSection title={controller.model_name}>
      <PanelSectionRow>
        <div
          style={{
            display: "flex",
            flexDirection: "column",
            gap: "4px",
            fontSize: "12px",
            width: "100%",
          }}
        >
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
            <span style={{ opacity: 0.85 }}>
              {controller.transport === "usb" ? "USB Wired" : "Bluetooth"}
              {controller.battery_percent !== null ? ` · ${controller.battery_percent}%` : ""}
            </span>
            <span
              style={{
                backgroundColor: badge.color,
                color: "#111",
                fontWeight: 700,
                fontSize: "10px",
                padding: "2px 6px",
                borderRadius: "3px",
              }}
            >
              {badge.label}
            </span>
          </div>

          <div>
            <strong>Current firmware:</strong>{" "}
            {controller.firmware ?? "Unknown"}{" "}
            <span style={{ opacity: 0.7 }}>
              (
              {controller.firmware_source === "exact_gip"
                ? "exact"
                : controller.firmware_source === "ble_gatt"
                  ? "BLE GATT"
                  : controller.firmware_source === "usb_bcd"
                    ? "USB major.minor"
                    : "unread"}
              )
            </span>
          </div>

          {latest && (
            <div>
              <strong>Latest Microsoft release:</strong> {latest.version}
            </div>
          )}

          <div style={{ opacity: 0.75, fontSize: "11px" }}>
            ID {controller.vid}:{controller.pid} · {SAFETY_LABEL[controller.safety_level]}
          </div>

          {controller.stage_versions.length > 0 && (
            <div style={{ opacity: 0.8, fontSize: "11px" }}>
              Stages:{" "}
              {controller.stage_versions
                .map((s) => `Part ${s.stage}=${s.version}`)
                .join(" · ")}
            </div>
          )}

          <IssueList issues={assessment.issues} />

          {safeCheck && (
            <div
              style={{
                marginTop: "6px",
                padding: "8px 10px",
                borderRadius: "4px",
                backgroundColor: safeCheckPassed
                  ? "rgba(82, 196, 26, 0.14)"
                  : "rgba(224, 82, 82, 0.14)",
                borderLeft: `3px solid ${safeCheckPassed ? "#52c41a" : "#e05252"}`,
                fontSize: "12px",
              }}
            >
              <div style={{ fontWeight: 700 }}>
                Safe Check: {safeCheckPassed ? "Compatible" : safeCheck.verdict ?? "Failed"}
              </div>
              <div style={{ opacity: 0.9 }}>{safeCheck.text ?? safeCheck.error}</div>
            </div>
          )}
        </div>
      </PanelSectionRow>

      {controller.transport === "usb" && controller.safety_level !== "unsupported" && (
        <>
          {!controller.firmware_exact && (
            <PanelSectionRow>
              <ButtonItem layout="below" disabled={disableControls} onClick={handleExactCheck}>
                {busyAction === "version"
                  ? "Reading Exact Version..."
                  : "Check Exact Version (Read-Only)"}
              </ButtonItem>
            </PanelSectionRow>
          )}

          <PanelSectionRow>
            <ButtonItem layout="below" disabled={disableControls} onClick={handleSafeCheck}>
              {busyAction === "probe"
                ? "Running Safe Check..."
                : safeCheckPassed
                  ? "Re-run Safe Check (Passed)"
                  : "Run Safe Check (Read-Only)"}
            </ButtonItem>
          </PanelSectionRow>

          {latest && assessment.can_flash_now && (
            <PanelSectionRow>
              <ButtonItem
                layout="below"
                disabled={disableControls || (needsSafeCheckFirst && !safeCheckPassed)}
                onClick={() => confirmAndFlash(!assessment.needs_update)}
              >
                {needsSafeCheckFirst && !safeCheckPassed
                  ? "Run Safe Check First to Unlock Update"
                  : settings.dry_run_mode
                    ? `Dry-Run Update to ${latest.version}`
                    : assessment.needs_update
                      ? `Update Firmware to ${latest.version}`
                      : `Reinstall / Repair Firmware (${latest.version})`}
              </ButtonItem>
            </PanelSectionRow>
          )}
        </>
      )}
    </PanelSection>
  );
}
