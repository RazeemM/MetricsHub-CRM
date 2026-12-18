import { Anchor, Badge, Button, Card, Grid, Group, SegmentedControl, SimpleGrid, Stack, Table, Text, ThemeIcon, Title, Tooltip } from '@mantine/core'
import {
  IconArrowRight,
  IconBuilding,
  IconCalendarEvent,
  IconChecklist,
  IconCircleCheck,
  IconCircleX,
  IconFileInvoice,
  IconMail,
  IconMessageQuestion,
  IconNote,
  IconPhone,
  IconTargetArrow,
  IconUserPlus,
} from '@tabler/icons-react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api'
import { fmtDate, money } from '../labels'
import { InfoTip } from './ui'

interface Amount {
  currency: string
  amount: string
}
interface WhatsNewEvent {
  kind: 'opportunity_created' | 'stage_changed' | 'quote_created' | 'inquiry_opened' | 'inquiry_closed' | 'activity' | 'task_done' | 'account_created' | 'contact_created'
  at: string
  title: string
  detail: string | null
  link: string | null
  user: string | null
  amount?: string
  currency?: string
  outcome?: 'moved' | 'won' | 'lost' | 'closed' | 'converted'
  activity_type?: 'note' | 'call' | 'meeting' | 'email'
}
interface WhatsNewData {
  days: number
  counts: {
    new_opportunities: number
    new_opportunities_value: Amount[]
    won: number
    won_value: Amount[]
    lost: number
    lost_value: Amount[]
    stage_moves: number
    quotes: number
    activities: number
    activities_by_type: Record<string, number>
    inquiries_opened: number
    inquiries_closed: number
    inquiries_converted: number
    new_accounts: number
    new_contacts: number
  }
  new_opportunities: { id: number; title: string; account: string; brand: string; stage: string; amount: string; currency: string; owner: string | null; created_at: string }[]
  events: WhatsNewEvent[]
  truncated: boolean
}

const FILTERS: Record<string, { label: string; kinds: WhatsNewEvent['kind'][] }> = {
  all: { label: 'All', kinds: [] },
  deals: { label: 'Deals', kinds: ['opportunity_created', 'stage_changed', 'quote_created'] },
  activities: { label: 'Activities', kinds: ['activity', 'task_done'] },
  current: { label: 'Current activities', kinds: ['inquiry_opened', 'inquiry_closed'] },
  customers: { label: 'Accounts & contacts', kinds: ['account_created', 'contact_created'] },
}

const ACTIVITY_ICONS = { note: IconNote, call: IconPhone, meeting: IconCalendarEvent, email: IconMail }

/** Icon, colour and verb for each kind of event. Colour groups the kinds; the text always says what happened. */
function look(e: WhatsNewEvent): { icon: typeof IconNote; color: string; verb: string } {
  switch (e.kind) {
    case 'opportunity_created':
      return { icon: IconTargetArrow, color: 'violet', verb: 'New opportunity' }
    case 'stage_changed':
      if (e.outcome === 'won') return { icon: IconCircleCheck, color: 'green', verb: 'Won' }
      if (e.outcome === 'lost') return { icon: IconCircleX, color: 'red', verb: 'Lost' }
      return { icon: IconArrowRight, color: 'violet', verb: 'Stage changed' }
    case 'quote_created':
      return { icon: IconFileInvoice, color: 'indigo', verb: 'Quote' }
    case 'inquiry_opened':
      return { icon: IconMessageQuestion, color: 'orange', verb: 'New current activity' }
    case 'inquiry_closed':
      return { icon: IconMessageQuestion, color: e.outcome === 'converted' ? 'teal' : 'gray', verb: e.outcome === 'converted' ? 'Converted to a deal' : 'Current activity closed' }
    case 'task_done':
      return { icon: IconChecklist, color: 'blue', verb: 'Task done' }
    case 'activity': {
      const t = e.activity_type ?? 'note'
      return { icon: ACTIVITY_ICONS[t] ?? IconNote, color: 'blue', verb: t === 'email' ? 'Email' : t.charAt(0).toUpperCase() + t.slice(1) }
    }
    case 'account_created':
      return { icon: IconBuilding, color: 'cyan', verb: 'New account' }
    default:
      return { icon: IconUserPlus, color: 'cyan', verb: 'New contact' }
  }
}

export function ago(at: string) {
  const s = (Date.now() - new Date(at).getTime()) / 1000
  if (s < 3600) return `${Math.max(1, Math.round(s / 60))} min ago`
  if (s < 86400) return `${Math.round(s / 3600)} h ago`
  if (s < 86400 * 2) return 'yesterday'
  if (s < 86400 * 14) return `${Math.round(s / 86400)} days ago`
  return fmtDate(at)
}

const amounts = (a: Amount[]) => (a.length ? a.map((x) => money(x.amount, x.currency)).join(' + ') : null)

function Chip({ label, value, hint, color, info }: { label: string; value: ReactNode; hint?: ReactNode; color?: string; info?: string }) {
  return (
    <Card withBorder padding="xs" radius="md">
      <Group gap={4} wrap="nowrap">
        <Text size="xs" c="dimmed" fw={600} tt="uppercase" truncate>
          {label}
        </Text>
        <InfoTip info={info} size={12} />
      </Group>
      <Text fw={700} size="lg" c={color} lh={1.3}>
        {value}
      </Text>
      {hint && (
        <Text size="xs" c="dimmed" truncate>
          {hint}
        </Text>
      )}
    </Card>
  )
}

/** Dashboard dashlet: what happened in the last 7, 30 or 90 days. */
export function WhatsNew({ brandId }: { brandId: string | null }) {
  const [days, setDays] = useState('30')
  const [filter, setFilter] = useState('all')
  const [showAll, setShowAll] = useState(false)
  const { data: d } = useQuery({
    queryKey: ['whats-new', days, brandId],
    queryFn: () => api<WhatsNewData>('/dashboard/whats-new', { params: { days, brand_id: brandId ?? undefined, limit: 150 } }),
    placeholderData: keepPreviousData,
  })
  const c = d?.counts
  const kinds = FILTERS[filter].kinds
  const events = (d?.events ?? []).filter((e) => !kinds.length || kinds.includes(e.kind))
  const shown = showAll ? events : events.slice(0, 12)
  const period = days === '7' ? 'last 7 days' : days === '90' ? 'last 90 days' : 'last 30 days'
  const byType = c?.activities_by_type ?? {}
  const actHint = ['call', 'meeting', 'email', 'note']
    .filter((t) => byType[t])
    .map((t) => `${byType[t]} ${t}${byType[t] > 1 ? 's' : ''}`)
    .join(' · ')

  return (
    <Card withBorder>
      <Group justify="space-between" mb="sm" wrap="wrap">
        <Group gap={6}>
          <Title order={5}>What's new</Title>
          <InfoTip info="Everything that happened recently: deals created, moved, won or lost, quotes, activities logged, tasks done, current activities (queries, RFIs) and new accounts and contacts. The brand filter applies to deals, quotes and current activities; accounts and contacts are shared by both brands." />
          <Text size="sm" c="dimmed">
            {period}
          </Text>
        </Group>
        <SegmentedControl
          size="xs"
          value={days}
          onChange={(v) => {
            setDays(v)
            setShowAll(false)
          }}
          data={[
            { value: '7', label: '7 days' },
            { value: '30', label: '30 days' },
            { value: '90', label: '90 days' },
          ]}
        />
      </Group>
      {c && (
        <SimpleGrid cols={{ base: 2, sm: 3, lg: 6 }} spacing="xs" mb="md">
          <Chip label="New opportunities" value={c.new_opportunities} hint={amounts(c.new_opportunities_value) ?? 'no value yet'} color="violet" info="Opportunities created in the period, with their total value per currency." />
          <Chip label="Won" value={c.won} hint={amounts(c.won_value) ?? '—'} color="green" info="Deals moved to Won in the CRM during the period. Deals imported as already won (migration, quotes) are not counted here; they are in Won this quarter." />
          <Chip label="Lost" value={c.lost} hint={`${c.stage_moves} other stage move${c.stage_moves === 1 ? '' : 's'}`} info="Deals moved to Lost in the period. The second line counts the other stage changes." />
          <Chip label="Activities" value={c.activities} hint={[actHint, byType.task_done ? `${byType.task_done} task${byType.task_done > 1 ? 's' : ''} done` : ''].filter(Boolean).join(' · ') || 'none logged'} color="blue" info="Notes, calls, meetings and emails logged in the period, and tasks completed." />
          <Chip label="Current activities" value={c.inquiries_opened} hint={`opened · ${c.inquiries_closed + c.inquiries_converted} closed${c.inquiries_converted ? `, ${c.inquiries_converted} became deals` : ''}`} color="orange" info="Queries, RFIs and requests opened in the period, and how many were answered, closed or converted into deals." />
          <Chip label="New accounts" value={c.new_accounts} hint={`${c.new_contacts} new contact${c.new_contacts === 1 ? '' : 's'} · ${c.quotes} quote${c.quotes === 1 ? '' : 's'}`} color="cyan" info="Accounts and contacts added in the period (by hand, imports or website forms), and quotes generated." />
        </SimpleGrid>
      )}
      <Grid>
        <Grid.Col span={{ base: 12, lg: 5 }}>
          <Text size="sm" fw={600} mb={6}>
            New opportunities, largest first
          </Text>
          {d?.new_opportunities.length ? (
            <Table verticalSpacing={6} fz="sm">
              <Table.Tbody>
                {d.new_opportunities.map((o) => (
                  <Table.Tr key={o.id}>
                    <Table.Td>
                      <Anchor component={Link} to={`/opportunities/${o.id}`} size="sm" fw={500} lineClamp={1}>
                        {o.title}
                      </Anchor>
                      <Text size="xs" c="dimmed" lineClamp={1}>
                        {o.account} · {o.stage} · {fmtDate(o.created_at)}
                      </Text>
                    </Table.Td>
                    <Table.Td ta="right" style={{ whiteSpace: 'nowrap' }}>
                      {money(o.amount, o.currency)}
                    </Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          ) : (
            <Text size="sm" c="dimmed">
              No new opportunities in the {period}.
            </Text>
          )}
        </Grid.Col>
        <Grid.Col span={{ base: 12, lg: 7 }}>
          <Group justify="space-between" mb={6} wrap="wrap" gap="xs">
            <Text size="sm" fw={600}>
              Activity feed
            </Text>
            <SegmentedControl
              size="xs"
              value={filter}
              onChange={(v) => {
                setFilter(v)
                setShowAll(false)
              }}
              data={Object.entries(FILTERS).map(([value, f]) => ({ value, label: f.label }))}
            />
          </Group>
          {shown.length ? (
            <Stack gap={8}>
              {shown.map((e, i) => {
                const l = look(e)
                const Icon = l.icon
                return (
                  <Group key={`${e.kind}-${e.at}-${i}`} gap="sm" wrap="nowrap" align="flex-start">
                    <ThemeIcon size={26} radius="xl" variant="light" color={l.color}>
                      <Icon size={15} />
                    </ThemeIcon>
                    <div style={{ flex: 1, minWidth: 0 }}>
                      <Group gap={6} wrap="nowrap">
                        <Badge size="xs" variant="light" color={l.color} style={{ flexShrink: 0 }}>
                          {l.verb}
                        </Badge>
                        {e.link ? (
                          <Anchor component={Link} to={e.link} size="sm" fw={500} truncate>
                            {e.title}
                          </Anchor>
                        ) : (
                          <Text size="sm" fw={500} truncate>
                            {e.title}
                          </Text>
                        )}
                        {Number(e.amount ?? 0) > 0 && (e.kind !== 'stage_changed' || e.outcome !== 'moved') ? (
                          <Text size="xs" fw={600} style={{ whiteSpace: 'nowrap' }}>
                            {money(e.amount, e.currency)}
                          </Text>
                        ) : null}
                      </Group>
                      <Text size="xs" c="dimmed" truncate>
                        {[e.detail, e.user].filter(Boolean).join(' · ')}
                      </Text>
                    </div>
                    <Tooltip label={new Date(e.at).toLocaleString()}>
                      <Text size="xs" c="dimmed" style={{ whiteSpace: 'nowrap' }}>
                        {ago(e.at)}
                      </Text>
                    </Tooltip>
                  </Group>
                )
              })}
              {events.length > 12 && (
                <Button variant="subtle" size="xs" onClick={() => setShowAll(!showAll)}>
                  {showAll ? 'Show less' : `Show all ${events.length}${d?.truncated ? '+' : ''}`}
                </Button>
              )}
            </Stack>
          ) : (
            <Text size="sm" c="dimmed">
              Nothing in the {period}.
            </Text>
          )}
        </Grid.Col>
      </Grid>
    </Card>
  )
}
