import { ButtonItem, PanelSection, PanelSectionRow, ToggleField } from "@decky/ui";
import { toaster } from "@decky/api";
import { useState } from "react";
import { installUdevRule, refreshCatalogue, updateSettings } from "../api";
import type { CatalogueInfo, EngineInfo, PluginSettings, PluginSnapshot } from "../types";

interface SettingsSectionProps {
  settings: PluginSettings;
  catalogue: CatalogueInfo;
  engine: EngineInfo;
  busy: boolean;
  onSettings: (next: PluginSettings) => void;
  onSnapshot: (next: PluginSnapshot) => void;
}

export function SettingsSection({
  settings,
  catalogue,
  engine,
  busy,
  onSettings,
  onSnapshot,
}: SettingsSectionProps) {
  const [refreshing, setRefreshing] = useState(false);
  const [installingRule, setInstallingRule] = useState(false);

  const toggle = async (key: keyof PluginSettings, value: boolean) => {
    const next = await updateSettings({ [key]: value });
    onSettings(next);
  };

  const handleRefresh = async () => {
    setRefreshing(true);
    try {
      const { result, snapshot } = await refreshCatalogue();
      onSnapshot(snapshot);
      toaster.toast({
        title: result.ok ? "Firmware List Updated" : "Catalogue Refresh Failed",
        body: result.ok
          ? `Fetched Microsoft catalogue v${result.version ?? "latest"}.`
          : result.error ?? "Check internet connection.",
      });
    } finally {
      setRefreshing(false);
    }
  };

  const handleInstallRule = async () => {
    setInstallingRule(true);
    try {
      const { result, snapshot } = await installUdevRule();
      onSnapshot(snapshot);
      toaster.toast({
        title: result.ok ? "USB Rule Installed" : "USB Rule Failed",
        body: result.ok
          ? `Installed ${result.path}. Replug your controller if needed.`
          : result.error ?? "Requires root privileges.",
      });
    } finally {
      setInstallingRule(false);
    }
  };

  return (
    <PanelSection title="Settings & Diagnostics">
      <PanelSectionRow>
        <ToggleField
          label="Auto-Check on Connect"
          description="Automatically inspect Xbox controllers over USB and Bluetooth."
          checked={settings.auto_check_on_connect}
          onChange={(v) => toggle("auto_check_on_connect", v)}
        />
      </PanelSectionRow>

      <PanelSectionRow>
        <ToggleField
          label="SteamOS Toast Alerts"
          description="Notify immediately if a connected controller needs an update or has a firmware issue."
          checked={settings.toast_notifications}
          onChange={(v) => toggle("toast_notifications", v)}
        />
      </PanelSectionRow>

      <PanelSectionRow>
        <ToggleField
          label="Dry-Run Mode"
          description="Verify downloads and run all safety checks without writing to controller flash."
          checked={settings.dry_run_mode}
          onChange={(v) => toggle("dry_run_mode", v)}
        />
      </PanelSectionRow>

      <PanelSectionRow>
        <ButtonItem layout="below" disabled={busy || refreshing} onClick={handleRefresh}>
          {refreshing ? "Checking Microsoft Servers..." : "Refresh Microsoft Firmware List"}
        </ButtonItem>
      </PanelSectionRow>

      <PanelSectionRow>
        <ButtonItem layout="below" disabled={busy || installingRule} onClick={handleInstallRule}>
          {installingRule ? "Installing USB Rule..." : "Install USB Permission Rule"}
        </ButtonItem>
      </PanelSectionRow>

      <PanelSectionRow>
        <div style={{ fontSize: "11px", opacity: 0.75, lineHeight: 1.45 }}>
          <div>
            <strong>Catalogue:</strong>{" "}
            {catalogue.source === "microsoft"
              ? `Microsoft live (v${catalogue.version ?? "?"}, ${catalogue.files} files)`
              : "Built-in offline list"}
          </div>
          <div>
            <strong>Engine:</strong>{" "}
            {engine.available
              ? `XPadZap ${engine.version ?? ""} (${engine.flash_enabled ? "flash ready" : "read-only"})`
              : "Not built (run scripts/build-backend.sh)"}
          </div>
        </div>
      </PanelSectionRow>
    </PanelSection>
  );
}
