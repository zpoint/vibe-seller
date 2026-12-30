import { ChatBotSection } from '../ChatBotSection'
import { ApiTokensPanel } from './ApiTokensPanel'
import { Dida365Panel } from './Dida365Panel'
import { AmazonAdsPanel } from './AmazonAdsPanel'
import { AdsWorkspacePanel } from './AdsWorkspacePanel'
import { WorkplaceCliPanel } from './WorkplaceCliPanel'
import { CustomMcpPanel } from './CustomMcpPanel'

export function IntegrationsPanel({
  isAdmin = false,
}: {
  isAdmin?: boolean
}) {
  return (
    <div className="space-y-4">
      {/* Order: Ads API, ads workspace, API keys, chat bots, workplace CLIs,
          Google Workspace, custom MCP servers, TickTick. */}
      <AmazonAdsPanel />
      <AdsWorkspacePanel isAdmin={isAdmin} />
      <ApiTokensPanel />
      <ChatBotSection isAdmin={isAdmin} />
      <WorkplaceCliPanel isAdmin={isAdmin} />
      <WorkplaceCliPanel isAdmin={isAdmin} google />
      <CustomMcpPanel isAdmin={isAdmin} />
      <Dida365Panel />
    </div>
  )
}
