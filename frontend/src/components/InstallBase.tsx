import { Accordion, Alert, Anchor, Badge, Button, Card, Group, List, ScrollArea, SegmentedControl, SimpleGrid, Stack, Table, Text, Title, Tooltip } from '@mantine/core'
import { DateInput } from '@mantine/dates'
import { Dropzone } from '@mantine/dropzone'
import { modals } from '@mantine/modals'
import { IconFileUpload, IconRefresh } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import dayjs from 'dayjs'
import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api'
import { useAuth } from '../auth'
import { useApiMutation } from '../hooks'
import { fmtDate } from '../labels'
import { AccountPicker } from './common'
import { DataTable, InfoTip, Stat } from './ui'

type Num = string | number
const qty = (v: Num | null | undefined) => (v === null || v === undefined ? '—' : Number(v).toLocaleString())

interface Match {
  csn: string
  name: string
  country: string | null
  lines: number
  subscriptions: number
  products: string[]
  account_id: number | null
  account: string | null
  how: 'csn' | 'name' | 'chosen' | 'new'
}
interface ImportResult {
  dry_run: boolean
  report_date: string
  rows: number
  customers: number
  subscriptions: number
  active_lines: number
  ended_lines: number
  created: number
  updated: number
  dropped: number
  accounts_created: number
  skus: number
  renewal_opportunities: number
  warnings: string[]
  matches: Match[]
}
const HOW: Record<Match['how'], { label: string; color: string; info: string }> = {
  csn: { label: 'Customer no.', color: 'teal', info: 'This BMC customer number was tied to the account by an earlier import.' },
  name: { label: 'Same name', color: 'blue', info: 'Matched on the name (accents and legal forms ignored). Check it.' },
  chosen: { label: 'Chosen', color: 'grape', info: 'Chosen by you.' },
  new: { label: 'New account', color: 'orange', info: 'No account found: a customer account will be created. Pick one if it exists under another name.' },
}

/** Admin card on Import / export: load BMC's install base report. */
export function InstallBaseImport() {
  const [file, setFile] = useState<File | null>(null)
  const [date, setDate] = useState<Date | null>(null)
  const [result, setResult] = useState<ImportResult | null>(null)
  const [overrides, setOverrides] = useState<Record<string, number | null>>({})
  const [show, setShow] = useState<'review' | 'all'>('review')
  const run = useApiMutation(
    (commit: boolean) => {
      const form = new FormData()
      form.append('file', file!)
      form.append('commit', String(commit))
      form.append('overrides', JSON.stringify(overrides))
      if (date) form.append('report_date', dayjs(date).format('YYYY-MM-DD'))
      return api<ImportResult>('/install-base/import', { method: 'POST', form })
    },
    {
      invalidate: [['install-base'], ['accounts'], ['account'], ['account-technologies'], ['opportunities'], ['board']],
      onSuccess: (r) => {
        setResult(r)
        if (!r.dry_run) setOverrides({})
      },
    },
  )
  const matches = result?.matches ?? []
  const rows = show === 'review' ? matches.filter((m) => m.how !== 'csn') : matches
  const toCreate = matches.filter((m) => (m.csn in overrides ? overrides[m.csn] === null : m.how === 'new')).length

  return (
    <Card withBorder mb="md">
      <Title order={5}>BMC install base (subscriptions)</Title>
      <Text size="sm" c="dimmed" mb="sm">
        Load BMC&apos;s “Sentry Install” report (.xlsx): what each customer owns of the Sentry products sold through BMC and until when, with BMC&apos;s customer and subscription numbers. It has no prices. Each import replaces the previous snapshot: a line missing from the new report is marked dropped.
      </Text>
      <Dropzone
        onDrop={(f) => {
          setFile(f[0])
          setResult(null)
          setOverrides({})
        }}
        accept={['application/vnd.openxmlformats-officedocument.spreadsheetml.sheet']}
        maxFiles={1}
        maxSize={20_000_000}
      >
        <Group justify="center" gap="xs" mih={60} style={{ pointerEvents: 'none' }}>
          <IconFileUpload size={28} stroke={1.5} />
          <Text size="sm">{file ? file.name : 'Drop the install base report (.xlsx) here or click to choose'}</Text>
        </Group>
      </Dropzone>
      <Group mt="sm" align="flex-end">
        <DateInput label="Report date" description="Read from the file name when empty" value={date} onChange={(d) => setDate(d ? dayjs(d).toDate() : null)} clearable valueFormat="DD MMM YYYY" w={200} />
        <Button variant="default" disabled={!file} loading={run.isPending && !run.variables} onClick={() => run.mutate(false)}>
          Read and review
        </Button>
        <Button
          disabled={!file || !result?.dry_run}
          loading={run.isPending && !!run.variables}
          onClick={() =>
            modals.openConfirmModal({
              title: 'Import the install base?',
              children: (
                <Text size="sm">
                  {result?.rows} lines of {result?.customers} customers. {toCreate > 0 ? `${toCreate} new customer account(s) will be created. ` : ''}Renewal opportunities open for subscriptions ending within 60 days that no MarketZone licence covers.
                </Text>
              ),
              labels: { confirm: 'Import', cancel: 'Cancel' },
              onConfirm: () => run.mutate(true),
            })
          }
        >
          Import
        </Button>
      </Group>
      {result && (
        <Stack gap="xs" mt="md">
          <Alert color={result.dry_run ? 'blue' : 'green'} variant="light" title={result.dry_run ? 'Review: nothing saved yet' : 'Imported'}>
            Report of {fmtDate(result.report_date)}: {result.rows} lines, {result.customers} customers, {result.subscriptions} subscriptions · {result.active_lines} active, {result.ended_lines} ended or expired · {result.skus} SKUs
            {!result.dry_run && (
              <>
                <br />
                {result.created} new lines · {result.updated} updated · {result.dropped} dropped (no longer in the report) · {result.accounts_created} accounts created · {result.renewal_opportunities} renewal opportunit{result.renewal_opportunities === 1 ? 'y' : 'ies'} opened
              </>
            )}
          </Alert>
          {result.warnings.length > 0 && (
            <Alert color="orange" variant="light" title="Notes">
              <List size="xs">
                {result.warnings.map((w) => (
                  <List.Item key={w}>{w}</List.Item>
                ))}
              </List>
            </Alert>
          )}
          {result.dry_run && (
            <>
              <Group justify="space-between">
                <Text size="sm" fw={600}>
                  Customers and their accounts
                </Text>
                <SegmentedControl
                  size="xs"
                  value={show}
                  onChange={(v) => setShow(v as 'review' | 'all')}
                  data={[
                    { value: 'review', label: `To check (${matches.filter((m) => m.how !== 'csn').length})` },
                    { value: 'all', label: `All (${matches.length})` },
                  ]}
                />
              </Group>
              <Text size="xs" c="dimmed">
                Pick the right account where the match is wrong, or clear it to create a new account. Your choices are kept when you import; the customer number then matches automatically next time.
              </Text>
              <ScrollArea.Autosize mah={460}>
                <Table fz="sm" withTableBorder stickyHeader verticalSpacing={4}>
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>BMC customer</Table.Th>
                      <Table.Th>Products</Table.Th>
                      <Table.Th w={110}>Match</Table.Th>
                      <Table.Th w={300}>Account</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {rows.length === 0 && (
                      <Table.Tr>
                        <Table.Td colSpan={4}>
                          <Text size="sm" c="dimmed">
                            Every customer number is known: nothing to check.
                          </Text>
                        </Table.Td>
                      </Table.Tr>
                    )}
                    {rows.map((m) => {
                      const chosen = m.csn in overrides
                      const value = chosen ? overrides[m.csn] : m.account_id
                      const how = chosen ? (overrides[m.csn] ? 'chosen' : 'new') : m.how
                      return (
                        <Table.Tr key={m.csn}>
                          <Table.Td>
                            <Text size="sm" fw={500}>
                              {m.name}
                            </Text>
                            <Text size="xs" c="dimmed">
                              no. {m.csn}
                              {m.country ? ` · ${m.country}` : ''} · {m.subscriptions} subscription{m.subscriptions === 1 ? '' : 's'}
                            </Text>
                          </Table.Td>
                          <Table.Td>
                            <Text size="xs" lineClamp={2}>
                              {m.products.join(', ')}
                            </Text>
                          </Table.Td>
                          <Table.Td>
                            <Tooltip label={HOW[how].info} multiline w={260} withArrow>
                              <Badge size="sm" variant="light" color={HOW[how].color}>
                                {HOW[how].label}
                              </Badge>
                            </Tooltip>
                          </Table.Td>
                          <Table.Td>
                            <AccountPicker
                              size="xs"
                              value={value ?? null}
                              initialLabel={chosen ? undefined : (m.account ?? undefined)}
                              placeholder="Create a new account"
                              onChange={(v) => setOverrides((o) => ({ ...o, [m.csn]: v }))}
                            />
                          </Table.Td>
                        </Table.Tr>
                      )
                    })}
                  </Table.Tbody>
                </Table>
              </ScrollArea.Autosize>
            </>
          )}
        </Stack>
      )}
    </Card>
  )
}

// ---------------------------------------------------------------- account
interface IbLine {
  id: number
  csn: string
  subscription_number: string | null
  charge_number: string | null
  product_name: string
  rate_plan_name: string | null
  product_status: string | null
  family_code: string | null
  revenue_type: string | null
  service_type: string | null
  quantity: Num
  subscription_start: string | null
  subscription_end: string | null
  product_end: string | null
  removed: boolean
  partner_hint: string | null
  dropped_at: string | null
  renewal_opportunity_id: number | null
  status: 'active' | 'ended' | 'removed' | 'dropped' | 'expired'
}
interface IbSubscription {
  subscription_number: string | null
  csn: string
  start: string | null
  end: string | null
  partner_hint: string | null
  agreement_name: string | null
  currency: string | null
  status: string
  lines: IbLine[]
}
const LINE_STATUS: Record<string, { label: string; color: string; info: string }> = {
  active: { label: 'Active', color: 'green', info: 'In the latest install base.' },
  ended: { label: 'Product ended', color: 'gray', info: 'The product ended before the report date, within a subscription that goes on (replaced or dropped).' },
  removed: { label: 'Removed', color: 'gray', info: 'BMC flags this product as removed from the subscription.' },
  dropped: { label: 'Dropped', color: 'red', info: 'No longer in a later install base report.' },
  expired: { label: 'Expired', color: 'orange', info: 'The subscription end date has passed.' },
}
const platformOf = (l: IbLine) => ((l.family_code ?? '').toUpperCase().endsWith('SAAS') ? 'BMC Helix SaaS' : /truesight/i.test(l.product_name) ? 'TrueSight' : /helix|onprem/i.test(l.product_name) ? 'BMC Helix OnPrem' : null)

/** The account's subscriptions in BMC's install base (Licences tab). */
export function AccountInstallBase({ accountId }: { accountId: number }) {
  const { data } = useQuery({
    queryKey: ['install-base', 'account', accountId],
    queryFn: () => api<{ customer_numbers: { csn: string; name: string }[]; report_date: string | null; subscriptions: IbSubscription[] }>(`/accounts/${accountId}/install-base`),
  })
  const [showEnded, setShowEnded] = useState(false)
  if (!data || (data.subscriptions.length === 0 && data.customer_numbers.length === 0)) return null
  return (
    <Card withBorder mt="md">
      <Group justify="space-between" mb={4}>
        <Title order={5}>
          BMC install base
          <InfoTip info="What BMC's install base report says the customer owns of the Sentry products, and until when. No prices: the licences above are what was invoiced." />
        </Title>
        <Text size="xs" c="dimmed">
          {data.customer_numbers.map((c) => `BMC customer no. ${c.csn}${c.name ? ` (${c.name})` : ''}`).join(' · ')}
          {data.report_date ? ` · report of ${fmtDate(data.report_date)}` : ''}
        </Text>
      </Group>
      <Stack gap="sm">
        {data.subscriptions.map((s) => {
          const lines = s.lines.filter((l) => showEnded || l.status === 'active')
          return (
            <div key={s.subscription_number ?? s.csn}>
              <Group gap="xs" mb={2}>
                <Text size="sm" fw={600}>
                  Subscription {s.subscription_number ?? '?'}
                </Text>
                <Badge size="xs" variant="light" color={LINE_STATUS[s.status]?.color ?? 'gray'}>
                  {LINE_STATUS[s.status]?.label ?? s.status}
                </Badge>
                <Text size="xs" c="dimmed">
                  {s.start ? `${fmtDate(s.start)} → ` : 'ends '}
                  {fmtDate(s.end)}
                  {s.partner_hint ? ` · partner: ${s.partner_hint}…` : ''}
                  {s.currency ? ` · ${s.currency}` : ''}
                </Text>
              </Group>
              {lines.length > 0 && (
                <Table fz="xs" verticalSpacing={2} withRowBorders={false}>
                  <Table.Tbody>
                    {lines.map((l) => (
                      <Table.Tr key={l.id} style={{ opacity: l.status === 'active' ? 1 : 0.6 }}>
                        <Table.Td>
                          {l.product_name}
                          {platformOf(l) && (
                            <Text span size="xs" c="dimmed">
                              {' '}
                              · {platformOf(l)}
                            </Text>
                          )}
                        </Table.Td>
                        <Table.Td ta="right">{qty(l.quantity)}</Table.Td>
                        <Table.Td>
                          {l.revenue_type}
                          {l.service_type && l.service_type !== l.revenue_type ? ` · ${l.service_type}` : ''}
                        </Table.Td>
                        <Table.Td>
                          {l.product_status && l.product_status !== 'AVAILABLE' && (
                            <Badge size="xs" variant="outline" color="orange" mr={4}>
                              {l.product_status.toLowerCase()}
                            </Badge>
                          )}
                          <Tooltip label={LINE_STATUS[l.status].info} withArrow multiline w={240}>
                            <Badge size="xs" variant="light" color={LINE_STATUS[l.status].color}>
                              {LINE_STATUS[l.status].label}
                            </Badge>
                          </Tooltip>
                        </Table.Td>
                        <Table.Td>
                          {l.renewal_opportunity_id && (
                            <Anchor component={Link} to={`/opportunities/${l.renewal_opportunity_id}`} size="xs">
                              renewal
                            </Anchor>
                          )}
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              )}
            </div>
          )
        })}
        {data.subscriptions.some((s) => s.lines.some((l) => l.status !== 'active')) && (
          <Anchor size="xs" component="button" onClick={() => setShowEnded((v) => !v)}>
            {showEnded ? 'Hide ended, removed and dropped lines' : 'Show ended, removed and dropped lines'}
          </Anchor>
        )}
      </Stack>
    </Card>
  )
}

// ---------------------------------------------------------------- insights
interface Summary {
  report_date: string | null
  filename: string | null
  customers: number
  subscriptions: number
  active_lines: number
  ending_90d: { customers: number; subscriptions: number }
  transition_customers: number
  perpetual_customers: number
  platforms: Record<string, number>
  by_quarter: { quarter: string; subscriptions: number; customers: number; lines: number }[]
  skus: number
}
interface Compare {
  missing_in_crm: { account_id: number; account: string; family: string; products: string[]; quantity: Num; end: string | null; service_types: string[] }[]
  not_in_install_base: { account_id: number; account: string; family: string; product: string; quantity: Num; renewal_date: string | null; status: string }[]
  dropped: { account_id: number; account: string; product: string; quantity: Num; subscription_number: string | null; subscription_end: string | null; dropped_at: string }[]
}
interface Target {
  account_id: number
  account: string
  transition: string[]
  perpetual: string[]
  platforms: string[]
  next_end: string | null
  obsolete_on: string | null
  open_opportunities: number
}
interface Sku {
  smart_number: string
  product_name: string
  marketing_name: string | null
  segment: string | null
  status: string | null
  schedule_status: string | null
  obsolete_on: string | null
}

const Acc = ({ id, name }: { id: number; name: string }) => (
  <Anchor component={Link} to={`/accounts/${id}?tab=licences`} size="sm">
    {name}
  </Anchor>
)

/** Insights tab: the install base, renewals by quarter, migration targets, and what differs from the CRM. */
export function InstallBaseInsights() {
  const { isAdmin } = useAuth()
  const { data: s } = useQuery({ queryKey: ['install-base', 'summary'], queryFn: () => api<Summary>('/install-base/summary') })
  const { data: cmp } = useQuery({ queryKey: ['install-base', 'compare'], queryFn: () => api<Compare>('/install-base/compare'), enabled: !!s?.report_date })
  const { data: targets } = useQuery({ queryKey: ['install-base', 'migration'], queryFn: () => api<Target[]>('/install-base/migration'), enabled: !!s?.report_date })
  const { data: skus } = useQuery({ queryKey: ['install-base', 'skus'], queryFn: () => api<Sku[]>('/install-base/skus'), enabled: !!s?.skus })
  const [diff, setDiff] = useState<'missing' | 'not_in' | 'dropped'>('missing')
  const renewals = useApiMutation((dry: boolean) => api<{ created: number; added: number; noted: number; covered: number; planned: unknown[] }>('/install-base/renewal-opportunities', { method: 'POST', body: { dry_run: dry } }), {
    invalidate: [['install-base'], ['opportunities'], ['board']],
  })
  const quarters = useMemo(() => s?.by_quarter.slice(0, 12) ?? [], [s])
  if (!s) return null
  if (!s.report_date)
    return (
      <Alert color="blue" variant="light">
        No install base imported yet. An administrator loads BMC&apos;s “Sentry Install” report on <Anchor component={Link} to="/import">Import / export</Anchor>.
      </Alert>
    )
  const max = Math.max(1, ...quarters.map((q) => q.subscriptions))
  return (
    <Stack>
      <Text size="sm" c="dimmed">
        From BMC&apos;s install base report of {fmtDate(s.report_date)} ({s.filename}): what customers own of the Sentry products sold through BMC, without prices. Platforms: {Object.entries(s.platforms).map(([k, n]) => `${k} ${n}`).join(' · ')} customers.
      </Text>
      <SimpleGrid cols={{ base: 2, md: 4 }}>
        <Stat label="Customers" value={s.customers} hint={`${s.subscriptions} subscriptions · ${s.active_lines} active lines`} />
        <Stat label="Ending within 90 days" value={s.ending_90d.subscriptions} hint={`subscriptions of ${s.ending_90d.customers} customers`} tone={s.ending_90d.subscriptions ? 'orange' : undefined} info="Subscriptions (not perpetual licences) whose end date is within 90 days. Renewal opportunities open 60 days ahead for those no MarketZone licence covers." />
        <Stat label="On Transition products" value={s.transition_customers} hint="customers: BMC is phasing these products out" />
        <Stat label="With perpetual licences" value={s.perpetual_customers} hint="customers: candidates for subscription" />
      </SimpleGrid>

      <Card withBorder>
        <Group justify="space-between" mb="xs">
          <Title order={5}>Subscriptions ending, by quarter</Title>
          {isAdmin && (
            <Group gap="xs">
              <Button size="xs" variant="default" loading={renewals.isPending && renewals.variables === true} onClick={() => renewals.mutate(true)}>
                Preview renewals
              </Button>
              <Button size="xs" variant="light" leftSection={<IconRefresh size={14} />} loading={renewals.isPending && renewals.variables === false} onClick={() => renewals.mutate(false)}>
                Open renewal opportunities now
              </Button>
            </Group>
          )}
        </Group>
        {renewals.data && (
          <Alert color="blue" variant="light" mb="xs">
            {renewals.variables ? 'Preview: ' : ''}
            {renewals.variables ? `${renewals.data.planned.length} account(s) would get a renewal opportunity or a note` : `${renewals.data.created} opened, ${renewals.data.added} added to, ${renewals.data.noted} noted`} · {renewals.data.covered} line(s) left to the MarketZone renewals. It also runs every day.
          </Alert>
        )}
        <Stack gap={4}>
          {quarters.map((q) => (
            <Group key={q.quarter} gap="sm" wrap="nowrap">
              <Text size="sm" w={70}>
                {q.quarter}
              </Text>
              <div style={{ flex: 1, background: 'var(--mantine-color-default-hover)', borderRadius: 4, height: 14 }}>
                <div style={{ width: `${(q.subscriptions / max) * 100}%`, background: 'var(--mantine-primary-color-filled)', borderRadius: 4, height: 14 }} />
              </div>
              <Text size="sm" w={230} ta="right">
                {q.subscriptions} subscription{q.subscriptions === 1 ? '' : 's'} · {q.customers} customer{q.customers === 1 ? '' : 's'}
              </Text>
            </Group>
          ))}
        </Stack>
      </Card>

      <Card withBorder>
        <Title order={5} mb={4}>
          Migration targets
        </Title>
        <Text size="sm" c="dimmed" mb="xs">
          Customers on products BMC marks Transition (being phased out), or on perpetual licences: candidates for the BMC Helix Sentry bundles and subscriptions.
        </Text>
        <DataTable
          rows={targets ?? []}
          rowKey={(r) => r.account_id}
          initial="e"
          initialDesc={false}
          empty="None."
          cols={[
            { key: 'a', label: 'Customer', render: (r) => <Acc id={r.account_id} name={r.account} />, sort: (r) => r.account },
            { key: 'p', label: 'Platform', render: (r) => r.platforms.join(', '), sort: (r) => r.platforms.join() },
            { key: 't', label: 'Transition products', render: (r) => <Text size="xs">{r.transition.join(', ') || '—'}</Text>, sort: (r) => r.transition.length },
            { key: 'pp', label: 'Perpetual', render: (r) => <Text size="xs">{r.perpetual.join(', ') || '—'}</Text>, sort: (r) => r.perpetual.length },
            { key: 'e', label: 'Next end', render: (r) => fmtDate(r.next_end), sort: (r) => r.next_end ?? '9999' },
            { key: 'o', label: 'Obsolete', info: 'Earliest projected obsolete date of its products, from BMC’s SKU list.', render: (r) => fmtDate(r.obsolete_on), sort: (r) => r.obsolete_on ?? '9999' },
            { key: 'd', label: 'Open deals', align: 'right', render: (r) => r.open_opportunities, sort: (r) => r.open_opportunities },
          ]}
        />
      </Card>

      <Card withBorder>
        <Group justify="space-between" mb="xs">
          <Title order={5}>Install base vs CRM licences</Title>
          <SegmentedControl
            size="xs"
            value={diff}
            onChange={(v) => setDiff(v as typeof diff)}
            data={[
              { value: 'missing', label: `Not in the CRM (${cmp?.missing_in_crm.length ?? 0})` },
              { value: 'not_in', label: `Not in the install base (${cmp?.not_in_install_base.length ?? 0})` },
              { value: 'dropped', label: `Dropped (${cmp?.dropped.length ?? 0})` },
            ]}
          />
        </Group>
        {diff === 'missing' && (
          <>
            <Text size="xs" c="dimmed" mb="xs">
              Product families BMC says the customer owns, with no licence of that family in the CRM: typically prepaid multi-year subscriptions and perpetual licences that no recent MarketZone report shows, or a customer under another account name.
            </Text>
            <DataTable
              rows={cmp?.missing_in_crm ?? []}
              rowKey={(r) => `${r.account_id}-${r.family}`}
              empty="Nothing missing."
              cols={[
                { key: 'a', label: 'Customer', render: (r) => <Acc id={r.account_id} name={r.account} />, sort: (r) => r.account },
                { key: 'f', label: 'Family', render: (r) => r.family, sort: (r) => r.family },
                { key: 'p', label: 'Products', render: (r) => <Text size="xs">{r.products.join(', ')}</Text> },
                { key: 's', label: 'Type', render: (r) => r.service_types.join(', '), sort: (r) => r.service_types.join() },
                { key: 'q', label: 'Qty', align: 'right', render: (r) => qty(r.quantity), sort: (r) => Number(r.quantity) },
                { key: 'e', label: 'Ends', render: (r) => fmtDate(r.end), sort: (r) => r.end ?? '' },
              ]}
            />
          </>
        )}
        {diff === 'not_in' && (
          <>
            <Text size="xs" c="dimmed" mb="xs">
              Active MarketZone licences in the CRM whose product family is not in the customer&apos;s install base: churned, migrated, or under another BMC customer. Check them before the renewal.
            </Text>
            <DataTable
              rows={cmp?.not_in_install_base ?? []}
              rowKey={(r) => `${r.account_id}-${r.product}`}
              empty="Nothing to check."
              cols={[
                { key: 'a', label: 'Customer', render: (r) => <Acc id={r.account_id} name={r.account} />, sort: (r) => r.account },
                { key: 'p', label: 'Licence', render: (r) => r.product, sort: (r) => r.product },
                { key: 'q', label: 'Qty', align: 'right', render: (r) => qty(r.quantity), sort: (r) => Number(r.quantity) },
                { key: 'r', label: 'Renewal', render: (r) => fmtDate(r.renewal_date), sort: (r) => r.renewal_date ?? '' },
              ]}
            />
          </>
        )}
        {diff === 'dropped' && (
          <>
            <Text size="xs" c="dimmed" mb="xs">
              Lines that were in an earlier install base report and are not in a later one.
            </Text>
            <DataTable
              rows={cmp?.dropped ?? []}
              rowKey={(r) => `${r.account_id}-${r.product}-${r.subscription_number}`}
              empty="Nothing dropped."
              cols={[
                { key: 'a', label: 'Customer', render: (r) => <Acc id={r.account_id} name={r.account} />, sort: (r) => r.account },
                { key: 'p', label: 'Product', render: (r) => r.product, sort: (r) => r.product },
                { key: 's', label: 'Subscription', render: (r) => r.subscription_number, sort: (r) => r.subscription_number ?? '' },
                { key: 'q', label: 'Qty', align: 'right', render: (r) => qty(r.quantity), sort: (r) => Number(r.quantity) },
                { key: 'd', label: 'Dropped in', render: (r) => fmtDate(r.dropped_at), sort: (r) => r.dropped_at },
              ]}
            />
          </>
        )}
      </Card>

      {!!skus?.length && (
        <Accordion variant="contained">
          <Accordion.Item value="skus">
            <Accordion.Control>BMC&apos;s Sentry SKU list ({skus.length})</Accordion.Control>
            <Accordion.Panel>
              <DataTable
                rows={skus}
                rowKey={(r) => r.smart_number}
                cols={[
                  { key: 'n', label: 'Product', render: (r) => r.product_name, sort: (r) => r.product_name },
                  { key: 'm', label: 'Marketing schedule', render: (r) => <Text size="xs">{r.marketing_name}</Text>, sort: (r) => r.marketing_name ?? '' },
                  { key: 'k', label: 'Smart number', render: (r) => r.smart_number, sort: (r) => r.smart_number },
                  { key: 'g', label: 'Segment', render: (r) => r.segment, sort: (r) => r.segment ?? '' },
                  { key: 's', label: 'Status', render: (r) => r.status, sort: (r) => r.status ?? '' },
                  { key: 'o', label: 'Obsolete', render: (r) => fmtDate(r.obsolete_on), sort: (r) => r.obsolete_on ?? '9999' },
                ]}
              />
            </Accordion.Panel>
          </Accordion.Item>
        </Accordion>
      )}
    </Stack>
  )
}
