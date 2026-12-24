import { Anchor, Badge, Button, Card, Checkbox, Group, Menu, Modal, Select, SimpleGrid, Stack, Text, Textarea, Title, Tooltip } from '@mantine/core'
import { modals } from '@mantine/modals'
import { IconCheck, IconDots, IconPlus, IconRefresh, IconWorldSearch, IconX } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import dayjs from 'dayjs'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api'
import { useAuth } from '../auth'
import { useApiMutation } from '../hooks'
import { fmtDate } from '../labels'
import type { AccountTechnologies, AccountTechnology, TechnologyRef } from '../types'
import { DataTable, Stat } from './ui'

export function useTechCatalog() {
  return useQuery({ queryKey: ['technologies'], queryFn: () => api<TechnologyRef[]>('/technologies'), staleTime: Infinity })
}

const STATUS: Record<AccountTechnology['status'], { label: string; color: string; info: string }> = {
  confirmed: { label: 'Confirmed', color: 'teal', info: 'Confirmed by a user.' },
  detected: { label: 'Detected', color: 'blue', info: 'BMC install base, licence, deal referred by the platform, or found on the website.' },
  mentioned: { label: 'Mentioned', color: 'gray', info: 'Only named in notes or deals: worth asking, not proof.' },
  rejected: { label: 'Not used', color: 'red', info: 'Marked as not used: hidden from lists and filters.' },
}
/** Mantine's grouped Select data: [{ group, items: [{ value, label }] }] (a flat item with a "group" key crashes it). */
function groupByCategory(techs: TechnologyRef[]) {
  const groups = new Map<string, { value: string; label: string }[]>()
  for (const t of techs) groups.set(t.category, [...(groups.get(t.category) ?? []), { value: t.key, label: t.name }])
  return [...groups].map(([group, items]) => ({ group, items }))
}
const SOURCE: Record<string, string> = { install_base: 'BMC install base', licence: 'Licence', deal: 'Deal', website: 'Website', mention: 'Mentioned in' }

/** Short platform names for list rows. */
export function TechBadges({ keys, max = 3 }: { keys?: string[]; max?: number }) {
  const { data: catalog } = useTechCatalog()
  if (!keys?.length) return null
  const name = (k: string) => catalog?.find((t) => t.key === k)?.name ?? k
  const short = (k: string) => name(k).replace(/ \(.*\)$/, '').replace(' / PATROL', '').replace('Azure Monitor / Application Insights', 'Azure Monitor')
  return (
    <Tooltip label={keys.map(name).join(', ')} disabled={keys.length <= max} withArrow>
      <Group gap={4} miw={150}>
        {keys.slice(0, max).map((k) => (
          <Badge key={k} size="xs" variant="light" color="grape" style={{ textTransform: 'none', overflow: 'visible' }} maw="none">
            {short(k)}
          </Badge>
        ))}
        {keys.length > max && (
          <Text size="xs" c="dimmed">
            +{keys.length - max}
          </Text>
        )}
      </Group>
    </Tooltip>
  )
}

/** The account page card: platforms, their evidence, corrections and the website check. */
export function AccountTechnologiesCard({ accountId, isPlatform }: { accountId: number; isPlatform: boolean }) {
  const { canWrite } = useAuth()
  const { data: catalog } = useTechCatalog()
  const key = ['account-technologies', accountId]
  const { data } = useQuery({ queryKey: key, queryFn: () => api<AccountTechnologies>(`/accounts/${accountId}/technologies`), enabled: !isPlatform })
  const invalidate = [key, ['accounts']]
  const check = useApiMutation(() => api(`/accounts/${accountId}/technologies/check`, { method: 'POST' }), { invalidate, success: 'Website checked' })
  const set = useApiMutation((v: { key: string; status: string | null; note?: string }) => api(`/accounts/${accountId}/technologies/${v.key}`, { method: 'PUT', body: { status: v.status, note: v.note ?? null } }), { invalidate })
  const [adding, setAdding] = useState(false)
  const [addKey, setAddKey] = useState<string | null>(null)
  const [addNote, setAddNote] = useState('')
  const [showRejected, setShowRejected] = useState(false)
  if (isPlatform) return null
  const items = (data?.items ?? []).filter((i) => showRejected || i.status !== 'rejected')
  const rejected = (data?.items ?? []).filter((i) => i.status === 'rejected').length
  const known = new Set((data?.items ?? []).filter((i) => i.status !== 'mentioned').map((i) => i.key))

  return (
    <Card withBorder>
      <Group justify="space-between" mb="xs" wrap="nowrap">
        <Title order={5}>Observability platforms</Title>
        {canWrite && (
          <Group gap={4}>
            <Tooltip label="Add a platform you know they use">
              <Button size="compact-xs" variant="subtle" onClick={() => setAdding(true)} aria-label="Add a platform">
                <IconPlus size={14} />
              </Button>
            </Tooltip>
            <Tooltip label="Check the website again now">
              <Button size="compact-xs" variant="subtle" loading={check.isPending} onClick={() => check.mutate(undefined)} aria-label="Check the website">
                <IconRefresh size={14} />
              </Button>
            </Tooltip>
          </Group>
        )}
      </Group>
      <Stack gap="xs">
        {data && items.length === 0 && (
          <Text size="sm" c="dimmed">
            Nothing known yet: no BMC licence, no deal referred by a platform, nothing on the website.
          </Text>
        )}
        {items.map((i) => (
          <div key={i.key} style={{ opacity: i.status === 'rejected' ? 0.6 : 1 }}>
            <Group justify="space-between" gap={4} wrap="nowrap">
              <Group gap={6} wrap="nowrap">
                <Text size="sm" fw={600} td={i.status === 'rejected' ? 'line-through' : undefined}>
                  {i.name}
                </Text>
                <Tooltip label={STATUS[i.status].info} withArrow>
                  <Badge size="xs" variant="light" color={STATUS[i.status].color}>
                    {STATUS[i.status].label}
                  </Badge>
                </Tooltip>
              </Group>
              {canWrite && (
                <Menu position="bottom-end" withinPortal>
                  <Menu.Target>
                    <Button size="compact-xs" variant="subtle" color="gray" aria-label={`Change ${i.name}`}>
                      <IconDots size={14} />
                    </Button>
                  </Menu.Target>
                  <Menu.Dropdown>
                    {i.status !== 'confirmed' && (
                      <Menu.Item leftSection={<IconCheck size={14} />} onClick={() => set.mutate({ key: i.key, status: 'confirmed' })}>
                        Confirm: they use it
                      </Menu.Item>
                    )}
                    {i.status !== 'rejected' && (
                      <Menu.Item
                        leftSection={<IconX size={14} />}
                        onClick={() =>
                          modals.openConfirmModal({
                            title: `Mark ${i.name} as not used?`,
                            children: <Text size="sm">It is hidden from the accounts list and its filters, whatever the evidence. You can undo it.</Text>,
                            labels: { confirm: 'Not used', cancel: 'Cancel' },
                            onConfirm: () => set.mutate({ key: i.key, status: 'rejected' }),
                          })
                        }
                      >
                        Not used
                      </Menu.Item>
                    )}
                    {(i.status === 'confirmed' || i.status === 'rejected') && (
                      <Menu.Item leftSection={<IconRefresh size={14} />} onClick={() => set.mutate({ key: i.key, status: null })}>
                        Undo: go by the evidence
                      </Menu.Item>
                    )}
                  </Menu.Dropdown>
                </Menu>
              )}
            </Group>
            {(i.status === 'confirmed' || i.status === 'rejected') && (
              <Text size="xs" c="dimmed">
                {STATUS[i.status].label} by {i.set_by ?? 'a user'}
                {i.set_at ? ` on ${fmtDate(i.set_at)}` : ''}
                {i.note ? `: ${i.note}` : ''}
              </Text>
            )}
            {i.evidence.slice(0, 3).map((e, n) => (
              <Text key={n} size="xs" c="dimmed" lineClamp={2}>
                <Text span size="xs" fw={600} c={e.strength === 'low' ? 'dimmed' : undefined}>
                  {SOURCE[e.source]}:{' '}
                </Text>
                {e.link ? (
                  e.link.startsWith('/') ? (
                    <Anchor component={Link} to={e.link} size="xs" c="dimmed" underline="always">
                      {e.detail}
                    </Anchor>
                  ) : (
                    <Anchor href={e.link} target="_blank" size="xs" c="dimmed" underline="always">
                      {e.detail}
                    </Anchor>
                  )
                ) : (
                  e.detail
                )}
              </Text>
            ))}
            {i.evidence.length > 3 && (
              <Text size="xs" c="dimmed">
                and {i.evidence.length - 3} more
              </Text>
            )}
          </div>
        ))}
        {rejected > 0 && (
          <Checkbox size="xs" label={`Show ${rejected} marked as not used`} checked={showRejected} onChange={(e) => setShowRejected(e.currentTarget.checked)} />
        )}
        {data && (
          <Group gap={6} wrap="nowrap" align="flex-start">
            <IconWorldSearch size={14} style={{ marginTop: 2, flexShrink: 0 }} color="var(--mantine-color-dimmed)" />
            <Text size="xs" c="dimmed">
              {data.pending
                ? 'Website check queued: it runs in the background within a few minutes.'
                : data.checked_at
                  ? <>Website {data.url ? <Anchor href={data.url} target="_blank" size="xs" c="dimmed" underline="always">{data.url.replace(/^https?:\/\//, '').replace(/\/$/, '')}</Anchor> : null} checked {dayjs(data.checked_at).format('D MMM YYYY')}: {data.note}</>
                  : 'Website not checked yet.'}
            </Text>
          </Group>
        )}
      </Stack>
      <Modal opened={adding} onClose={() => setAdding(false)} title="Add an observability platform">
        <Stack>
          <Select
            label="Platform"
            searchable
            data={groupByCategory((catalog ?? []).filter((t) => !known.has(t.key)))}
            value={addKey}
            onChange={setAddKey}
          />
          <Textarea label="How do we know?" placeholder="e.g. told us on the call of 12 Jan" value={addNote} onChange={(e) => setAddNote(e.target.value)} autosize minRows={2} />
          <Group justify="flex-end">
            <Button variant="default" onClick={() => setAdding(false)}>
              Cancel
            </Button>
            <Button
              disabled={!addKey}
              loading={set.isPending}
              onClick={() =>
                set.mutate(
                  { key: addKey!, status: 'confirmed', note: addNote },
                  {
                    onSuccess: () => {
                      setAdding(false)
                      setAddKey(null)
                      setAddNote('')
                    },
                  },
                )
              }
            >
              Add
            </Button>
          </Group>
        </Stack>
      </Modal>
    </Card>
  )
}

interface TechSummary {
  accounts: number
  pending: number
  checked: number
  no_website: number
  unreachable: number
  last_checked_at: string | null
  with_any: number
  by_technology: { key: string; name: string; category: string; accounts: number; customers: number; on_website: number }[]
}

/** Insights tab: which platforms the accounts use, and the website check's progress. */
export function TechnologiesInsights() {
  const { isAdmin } = useAuth()
  const { data } = useQuery({
    queryKey: ['technologies-summary'],
    queryFn: () => api<TechSummary>('/technologies/summary'),
    refetchInterval: (q) => ((q.state.data?.pending ?? 0) > 0 ? 30_000 : false),
  })
  const [onlyNew, setOnlyNew] = useState(false)
  const checkAll = useApiMutation(() => api<{ queued: number }>('/technologies/check-all', { method: 'POST', body: { only_unchecked: onlyNew } }), {
    invalidate: [['technologies-summary']],
    success: 'Website checks queued',
  })
  if (!data) return null
  return (
    <Stack>
      <Text size="sm" c="dimmed">
        What each account runs, from BMC licences, deals referred by a platform partner, monitoring agents found on its website, and what your team confirmed. Notes that only mention a platform are not counted here.
      </Text>
      <SimpleGrid cols={{ base: 2, md: 4 }}>
        <Stat label="Accounts with a platform" value={data.with_any} hint={`of ${data.accounts} accounts (platform partners excluded)`} />
        <Stat label="Websites checked" value={data.checked} hint={data.last_checked_at ? `last ${dayjs(data.last_checked_at).format('D MMM YYYY HH:mm')}` : 'not yet'} info="Each account's website is checked once, then again when its website or domain changes, or when someone asks." />
        <Stat label="Waiting for a check" value={data.pending} tone={data.pending ? 'orange' : undefined} hint={data.pending ? 'running in the background, about 20 a minute' : 'none'} />
        <Stat label="Could not check" value={data.no_website + data.unreachable} hint={`${data.no_website} without a website · ${data.unreachable} unreachable`} info="Add a website or domain to an account (or a contact with a company email address) and it is checked again." />
      </SimpleGrid>
      <Card withBorder>
        <Title order={5} mb="xs">
          Platforms
        </Title>
        <DataTable
          rows={data.by_technology}
          rowKey={(r) => r.key}
          empty="No platform known yet."
          initial="n"
          cols={[
            { key: 'p', label: 'Platform', render: (r) => <Anchor component={Link} to={`/accounts?technology=${r.key}`} size="sm">{r.name}</Anchor>, sort: (r) => r.name },
            { key: 'c', label: 'Category', render: (r) => r.category, sort: (r) => r.category },
            { key: 'n', label: 'Accounts', align: 'right', render: (r) => r.accounts, sort: (r) => r.accounts },
            { key: 'cu', label: 'Customers', align: 'right', render: (r) => r.customers, sort: (r) => r.customers },
            { key: 'w', label: 'Seen on the website', info: 'Accounts whose website loads this platform\u2019s monitoring agent.', align: 'right', render: (r) => r.on_website, sort: (r) => r.on_website },
          ]}
        />
      </Card>
      {isAdmin && (
        <Card withBorder>
          <Title order={5} mb={4}>
            Check websites again
          </Title>
          <Text size="sm" c="dimmed" mb="sm">
            New accounts are checked automatically, and so is an account whose website or domain changes. Use this to check them all again, for example a few months from now.
          </Text>
          <Group>
            <Checkbox label="Only accounts never checked" checked={onlyNew} onChange={(e) => setOnlyNew(e.currentTarget.checked)} />
            <Button
              variant="light"
              leftSection={<IconRefresh size={16} />}
              loading={checkAll.isPending}
              onClick={() =>
                modals.openConfirmModal({
                  title: onlyNew ? 'Check accounts never checked?' : 'Check every account again?',
                  children: <Text size="sm">The CRM fetches each website's home page in the background, about 20 a minute. Findings marked as confirmed or not used by your team are kept.</Text>,
                  labels: { confirm: 'Start', cancel: 'Cancel' },
                  onConfirm: () => checkAll.mutate(undefined),
                })
              }
            >
              Check websites
            </Button>
          </Group>
        </Card>
      )}
    </Stack>
  )
}
