/** "Fit this size" export: presets and validation for the size limit the user types or picks. */

/** Must match the API's upper bound on target_size_mb (apps/api/src/schemas/export.py). */
export const MAX_SIZE_MB = 4000;

/** Offered as one-click choices. Deliberately not labelled with platform limits we have not verified. */
export const SIZE_PRESETS_MB = [8, 16, 50] as const;

/** A positive size in MB from user input, or null if it is not one the API would accept. */
export function parseSizeMb(input: string): number | null {
  const s = input.trim();
  if (!/^\d+(\.\d+)?$/.test(s)) return null;
  const mb = Number(s);
  if (!Number.isFinite(mb) || mb <= 0 || mb > MAX_SIZE_MB) return null;
  return mb;
}
