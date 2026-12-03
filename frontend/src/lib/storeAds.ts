/**
 * The server-owned store ad tables: `store-data/<slug>/ads/` holds
 * only the three tables `vibe_seller_sync_ad_tables` writes, and the
 * server refuses edits to them — so the page shows them read-only.
 * Segment match mirrors the server rule (`WorkspacePaths.
 * reject_ads_write`): `store-data`, any slug, `ads`, case-insensitive.
 */
export function isServerOwnedAdsPath(path: string | null): boolean {
  if (!path) return false
  const parts = path
    .replaceAll('\\', '/')
    .split('/')
    .filter(p => p && p !== '.')
  return (
    parts.length >= 3 &&
    parts[0].toLowerCase() === 'store-data' &&
    parts[2].toLowerCase() === 'ads'
  )
}
