import {
  ButtonItem,
  PanelSection,
  PanelSectionRow,
  staticClasses,
} from "@decky/ui";
import {
  addEventListener,
  definePlugin,
  removeEventListener,
  toaster,
} from "@decky/api";
import { useEffect, useState } from "react";
import { FaGamepad } from "react-icons/fa";
import { getState, scanNow } from "./api";
import { ControllerCard } from "./components/ControllerCard";
import { SettingsSection } from "./components/SettingsSection";
import { UpdateFlow } from "./components/UpdateFlow";
import type {
  FirmwareAlertEvent,
  PluginSnapshot,
  UpdateResult,
  UpdateState,
} from "./types";

function Content() {
  const [snapshot, setSnapshot] = useState<PluginSnapshot | null>(null);
  const [scanning, setScanning] = useState(false);

  useEffect(() => {
    let mounted = true;
    getState()
      .then((initial) => {
        if (mounted) setSnapshot(initial);
      })
      .catch((err) => console.error("Xbox Firmware Manager getState failed:", err));

    const onControllers = addEventListener<[PluginSnapshot]>(
      "controllers_updated",
      (next) => {
        if (mounted) setSnapshot(next);
      },
    );
    const onProgress = addEventListener<[UpdateState]>("update_progress", (next) => {
      if (mounted) {
        setSnapshot((prev) => (prev ? { ...prev, update_state: next } : prev));
      }
    });
    const onFinished = addEventListener<[UpdateResult]>("update_finished", (res) => {
      if (mounted) {
        setSnapshot((prev) =>
          prev
            ? {
                ...prev,
                update_state: {
                  ...prev.update_state,
                  active: false,
                  phase: res.ok && res.verified ? "complete" : "failed",
                  percent: res.ok ? 100 : prev.update_state.percent,
                  message: res.summary,
                  last_result: res,
                },
              }
            : prev,
        );
      }
    });

    return () => {
      mounted = false;
      removeEventListener("controllers_updated", onControllers);
      removeEventListener("update_progress", onProgress);
      removeEventListener("update_finished", onFinished);
    };
  }, []);

  const handleScan = async () => {
    setScanning(true);
    try {
      const next = await scanNow(false);
      setSnapshot(next);
    } catch (err) {
      toaster.toast({
        title: "Scan Failed",
        body: String(err),
      });
    } finally {
      setScanning(false);
    }
  };

  if (!snapshot) {
    return (
      <PanelSection title="Xbox Firmware Manager">
        <PanelSectionRow>
          <div style={{ fontSize: "13px", opacity: 0.8 }}>
            Checking connected Xbox controllers...
          </div>
        </PanelSectionRow>
      </PanelSection>
    );
  }

  const usbController = snapshot.controllers.find((c) => c.transport === "usb");

  return (
    <div>
      <UpdateFlow
        updateState={snapshot.update_state}
        activePidHex={usbController?.pid}
        onCleared={(cleared) =>
          setSnapshot((prev) => (prev ? { ...prev, update_state: cleared } : prev))
        }
      />

      <PanelSection title="Connected Xbox Controllers">
        <PanelSectionRow>
          <ButtonItem
            layout="below"
            disabled={scanning || snapshot.update_state.active}
            onClick={handleScan}
          >
            {scanning ? "Scanning USB & Bluetooth..." : "Scan Controllers Now"}
          </ButtonItem>
        </PanelSectionRow>

        {snapshot.controllers.length === 0 && (
          <PanelSectionRow>
            <div style={{ fontSize: "12px", opacity: 0.8, lineHeight: 1.45 }}>
              No Xbox controllers detected over USB or Bluetooth.
              <br />
              Connect an Xbox controller via Bluetooth to check its firmware, or plug it in with a
              USB data cable to update directly from SteamOS.
            </div>
          </PanelSectionRow>
        )}
      </PanelSection>

      {snapshot.controllers.map((ctrl) => (
        <ControllerCard
          key={ctrl.id}
          controller={ctrl}
          settings={snapshot.settings}
          updateActive={snapshot.update_state.active}
          onSnapshot={(next) => setSnapshot(next)}
        />
      ))}

      <SettingsSection
        settings={snapshot.settings}
        catalogue={snapshot.catalogue}
        engine={snapshot.engine}
        busy={snapshot.update_state.active}
        onSettings={(nextSettings) =>
          setSnapshot((prev) => (prev ? { ...prev, settings: nextSettings } : prev))
        }
        onSnapshot={(next) => setSnapshot(next)}
      />
    </div>
  );
}

export default definePlugin(() => {
  const alertListener = addEventListener<[FirmwareAlertEvent]>(
    "firmware_alert",
    (alert) => {
      toaster.toast({
        title: alert.title,
        body: alert.body,
        duration: 8000,
      });
    },
  );

  const finishListener = addEventListener<[UpdateResult]>(
    "update_finished",
    (result) => {
      toaster.toast({
        title: result.dry_run
          ? result.ok
            ? "Firmware Dry Run Passed"
            : "Firmware Dry Run Failed"
          : result.ok && result.verified
            ? "Xbox Controller Updated!"
            : "Xbox Firmware Update Needs Attention",
        body: result.summary,
        duration: 10000,
      });
    },
  );

  return {
    name: "Xbox Firmware Manager",
    titleView: <div className={staticClasses.Title}>Xbox Firmware Manager</div>,
    content: <Content />,
    icon: <FaGamepad />,
    onDismount() {
      removeEventListener("firmware_alert", alertListener);
      removeEventListener("update_finished", finishListener);
    },
  };
});
