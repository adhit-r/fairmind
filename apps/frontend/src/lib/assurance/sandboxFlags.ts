// These flags expose the UI. The API still checks permissions and run availability.
export const SANDBOX_INPUTS_ENABLED = process.env.NEXT_PUBLIC_ASSURANCE_V2_UI_ENABLED === 'true'
export const SANDBOX_RUNS_ENABLED = SANDBOX_INPUTS_ENABLED && process.env.NEXT_PUBLIC_ASSURANCE_V2_RUN_UI_ENABLED === 'true'
