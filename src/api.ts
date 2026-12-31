import { callable } from "@decky/api";
import type {
  PluginSettings,
  PluginSnapshot,
  RumbleTestResult,
  SafeCheckResult,
  UpdateState,
} from "./types";

export const getState = callable<[], PluginSnapshot>("get_state");

export const scanNow = callable<[refresh_catalogue?: boolean], PluginSnapshot>("scan_now");

export const refreshCatalogue = callable<
  [],
  { result: { ok: boolean; error?: string; version?: string }; snapshot: PluginSnapshot }
>("refresh_catalogue");

export const checkExactVersion = callable<
  [controller_id?: string],
  {
    result: {
      ok: boolean;
      version?: string;
      unfinished?: boolean;
      error?: string;
    };
    snapshot: PluginSnapshot;
  }
>("check_exact_version");

export const runSafeCheck = callable<
  [controller_id?: string],
  { result: SafeCheckResult; snapshot: PluginSnapshot }
>("run_safe_check");

export const startUpdate = callable<
  [
    file_name: string,
    expect_version: string,
    allow_unverified?: boolean,
    allow_downgrade?: boolean,
    dry_run?: boolean | null,
    reinstall?: boolean,
  ],
  { ok: boolean; started?: boolean; dry_run?: boolean; error?: string }
>("start_update");

export const clearUpdateResult = callable<[], UpdateState>("clear_update_result");

export const testControllerRumble = callable<[pid_hex?: string], RumbleTestResult>(
  "test_controller_rumble",
);

export const updateSettings = callable<[patch: Partial<PluginSettings>], PluginSettings>(
  "update_settings",
);

export const installUdevRule = callable<
  [],
  { result: { ok: boolean; path?: string; error?: string }; snapshot: PluginSnapshot }
>("install_udev_rule");
