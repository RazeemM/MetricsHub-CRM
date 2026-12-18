import { Badge, Button, Card, Checkbox, Group, Modal, MultiSelect, SegmentedControl, Select, SimpleGrid, Stack, Table, Text, Textarea, TextInput, Tooltip } from '@mantine/core'
import { DateInput } from '@mantine/dates'
import { useDebouncedValue } from '@mantine/hooks'
import { IconPlus, IconSearch, IconTargetArrow } from '@tabler/icons-react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import dayjs from 'dayjs'
import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../api'
import { useAuth } from '../auth'
import { AccountPicker, ContactPicker, PageHeader, Pager, UserPicker } from '../components/common'
import { Stat } from '../components/ui'
import { useApiMutation, useBrands } from '../hooks'
import { fmtDate, INQUIRY_CHANNELS, INQUIRY_KIND_COUNTS, INQUIRY_KINDS, INQUIRY_STATUS_COLORS, INQUIRY_STATUSES, PRIORITIES, toOptions } from '../labels'
import type { Inquiry, Page } from '../types'

interface Summary {
  open: number
  mine: number
  overdue: number
  opened_30d: number
  closed_30d: number
  converted_30d: number
  open_by_kind: Record<string, number>
}

export const INQUIRY_KEYS = [['inquiries'], ['inquiry'], ['inquiries-summary'], ['whats-new']]

export function StatusBadge({ status }: { status: string }) {
  return (
    <Badge variant="light" color={INQUIRY_STATUS_COLORS[status] ?? 'gray'}>
      {INQUIRY_STATUSES[status] ?? status}
    </Badge>
  )
}

export function PriorityBadge({ priority }: { priority: string }) {
  if (priority === 'normal') return null
  return (
    <Badge size="xs" variant={priority === 'high' ? 'filled' : 'outline'} color={priority === 'high' ? 'red' : 'gray'}>
      {PRIORITIES[priority]}
    </Badge>
  )
}

type Draft = Partial<Omit<Inquiry, 'received_on' | 'due_on'>> & { received_on?: Date | null; due_on?: Date | null }

const toDate = (s: string | null | undefined) => (s ? dayjs(s).toDate() : null)
const fromDate = (d: Date | string | null | undefined) => (d ? dayjs(d).format('YYYY-MM-DD') : null)

/** Create or edit a current activity. */
export function InquiryFormModal({
  opened,
  onClose,
  inquiry,
  defaults,
  onSaved,
}: {
  opened: boolean
  onClose: () => void
  inquiry?: Inquiry | null
  /** prefill for a new one, e.g. the account it is opened from */
  defaults?: Partial<Pick<Inquiry, 'account_id' | 'account' | 'referring_platform_id' | 'referring_platform'>>
  onSaved?: (i: Inquiry) => void
}) {
  const { data: brands } = useBrands()
  const { user } = useAuth()
  const [v, setV] = useState<Draft>({})
  useEffect(() => {
    if (!opened) return
    setV(
      inquiry
        ? { ...inquiry, received_on: toDate(inquiry.received_on), due_on: toDate(inquiry.due_on) }
        : { kind: 'query', status: 'open', priority: 'normal', received_on: new Date(), brand_id: user?.brand_id ?? null, ...defaults },
    )
    // defaults are read when the modal opens only, so a parent passing a new object each render can't reset the form
  }, [opened, inquiry, user])
  const set = <K extends keyof Draft>(k: K) => (val: Draft[K]) => setV((s) => ({ ...s, [k]: val }))
  const save = useApiMutation(
    (body: object) => (inquiry ? api<Inquiry>(`/inquiries/${inquiry.id}`, { method: 'PATCH', body }) : api<Inquiry>('/inquiries', { method: 'POST', body })),
    {
      invalidate: INQUIRY_KEYS,
      success: inquiry ? 'Saved' : 'Current activity added',
      onSuccess: (i) => {
        onClose()
        onSaved?.(i)
      },
    },
  )
  const statusOptions = toOptions(INQUIRY_STATUSES).filter((o) => o.value !== 'converted' || inquiry?.status === 'converted')
  return (
    <Modal opened={opened} onClose={onClose} title={inquiry ? 'Edit current activity' : 'New current activity'} size="lg">
      <form
        onSubmit={(e) => {
          e.preventDefault()
          save.mutate({
            title: v.title,
            kind: v.kind,
            status: v.status,
            priority: v.priority,
            channel: v.channel || null,
            brand_id: v.brand_id ?? null,
            account_id: v.account_id ?? null,
            contact_id: v.contact_id ?? null,
            referring_platform_id: v.referring_platform_id ?? null,
            owner_id: v.owner_id ?? null,
            received_on: fromDate(v.received_on),
            due_on: fromDate(v.due_on),
            description: v.description || null,
            outcome: v.outcome || null,
          })
        }}
      >
        <Stack>
          <TextInput label="What is it about?" placeholder="e.g. RFI: monitoring 400 Dell servers and 3 NetApp arrays" required value={v.title ?? ''} onChange={(e) => set('title')(e.target.value)} data-autofocus />
          <SimpleGrid cols={{ base: 1, sm: 3 }}>
            <Select label="Type" data={toOptions(INQUIRY_KINDS)} value={v.kind ?? 'query'} onChange={(x) => set('kind')(x ?? 'query')} allowDeselect={false} />
            <Select label="Status" data={statusOptions} value={v.status ?? 'open'} onChange={(x) => set('status')(x ?? 'open')} allowDeselect={false} disabled={v.status === 'converted'} />
            <Select label="Priority" data={toOptions(PRIORITIES)} value={v.priority ?? 'normal'} onChange={(x) => set('priority')((x ?? 'normal') as Inquiry['priority'])} allowDeselect={false} />
          </SimpleGrid>
          <SimpleGrid cols={{ base: 1, sm: 2 }}>
            <AccountPicker label="Account" value={v.account_id} initialLabel={(inquiry ?? defaults)?.account?.name} onChange={set('account_id')} allowCreate />
            <ContactPicker label="Contact" value={v.contact_id} accountId={v.account_id ?? undefined} initialLabel={inquiry?.contact?.full_name} onChange={set('contact_id')} allowCreate />
            <Select
              label="Brand"
              data={(brands ?? []).map((b) => ({ value: String(b.id), label: b.name }))}
              value={v.brand_id ? String(v.brand_id) : null}
              onChange={(x) => set('brand_id')(x ? Number(x) : null)}
              clearable
              placeholder="Not decided yet"
            />
            <Select label="Came in by" data={toOptions(INQUIRY_CHANNELS)} value={v.channel ?? null} onChange={(x) => set('channel')(x)} clearable />
            <AccountPicker label="Via platform" types={['platform_partner']} value={v.referring_platform_id} initialLabel={(inquiry ?? defaults)?.referring_platform?.name} onChange={set('referring_platform_id')} placeholder="BMC, Datadog… (if any)" />
            <UserPicker label="Owner" value={v.owner_id} onChange={set('owner_id')} placeholder="Me" />
            <DateInput label="Received" value={v.received_on ?? null} onChange={(d) => set('received_on')(d ? dayjs(d).toDate() : null)} valueFormat="DD MMM YYYY" />
            <DateInput label="Answer by" value={v.due_on ?? null} onChange={(d) => set('due_on')(d ? dayjs(d).toDate() : null)} valueFormat="DD MMM YYYY" clearable />
          </SimpleGrid>
          <Textarea label="Details" placeholder="The question or request, as received" autosize minRows={3} value={v.description ?? ''} onChange={(e) => set('description')(e.target.value)} />
          <Textarea label="Answer / outcome" placeholder="What was answered or decided" autosize minRows={2} value={v.outcome ?? ''} onChange={(e) => set('outcome')(e.target.value)} />
          <Group justify="flex-end">
            <Button variant="default" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" loading={save.isPending}>
              Save
            </Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  )
}

export default function CurrentActivities() {
  const nav = useNavigate()
  const { canWrite } = useAuth()
  const { data: brands } = useBrands()
  const [status, setStatus] = useState('open')
  const [mine, setMine] = useState(false)
  const [kind, setKind] = useState<string[]>([])
  const [brandId, setBrandId] = useState<string | null>(null)
  const [q, setQ] = useState('')
  const [debounced] = useDebouncedValue(q, 250)
  const [page, setPage] = useState(1)
  const [adding, setAdding] = useState(false)
  const params = { status, mine, kind, brand_id: brandId ?? undefined, q: debounced, page, page_size: 50 }
  const { data } = useQuery({ queryKey: ['inquiries', params], queryFn: () => api<Page<Inquiry>>('/inquiries', { params }), placeholderData: keepPreviousData })
  const { data: s } = useQuery({ queryKey: ['inquiries-summary', brandId], queryFn: () => api<Summary>('/inquiries/summary', { params: { brand_id: brandId ?? undefined } }) })
  const reset = <T,>(fn: (x: T) => void) => (x: T) => {
    fn(x)
    setPage(1)
  }

  return (
    <>
      <PageHeader
        help="current-activities"
        title="Current activities"
        subtitle="Queries, RFIs and requests you are working on that are not (yet) deals"
        actions={
          canWrite && (
            <Button leftSection={<IconPlus size={16} />} onClick={() => setAdding(true)}>
              New current activity
            </Button>
          )
        }
      />
      {s && (
        <SimpleGrid cols={{ base: 2, md: 4 }} mb="md">
          <Stat label="Open" hint={Object.entries(s.open_by_kind).map(([k, n]) => `${n} ${(INQUIRY_KIND_COUNTS[k] ?? [k, k])[n === 1 ? 0 : 1]}`).join(' · ') || 'nothing open'} info="Not yet answered, closed or converted into a deal.">
            {s.open}
          </Stat>
          <Stat label="Mine" hint="open, owned by me">
            {s.mine}
          </Stat>
          <Stat label="Overdue" tone={s.overdue ? 'red' : undefined} hint="past their answer-by date" info="Open current activities whose answer-by date has passed.">
            {s.overdue}
          </Stat>
          <Stat label="Last 30 days" hint={`${s.closed_30d} answered or closed · ${s.converted_30d} became deals`} info="Current activities opened in the last 30 days, and how many were closed or converted into opportunities.">
            {s.opened_30d} opened
          </Stat>
        </SimpleGrid>
      )}
      <Card withBorder p={0}>
        <Group p="sm" gap="sm" wrap="wrap">
          <SegmentedControl
            value={status}
            onChange={reset(setStatus)}
            data={[
              { value: 'open', label: 'Open' },
              { value: 'done', label: 'Answered & closed' },
              { value: 'all', label: 'All' },
            ]}
          />
          <TextInput placeholder="Search title, account, contact" leftSection={<IconSearch size={16} />} value={q} onChange={(e) => reset(setQ)(e.target.value)} w={260} />
          <MultiSelect placeholder="Type" data={toOptions(INQUIRY_KINDS)} value={kind} onChange={reset(setKind)} clearable w={220} />
          <Select placeholder="All brands" data={(brands ?? []).map((b) => ({ value: String(b.id), label: b.name }))} value={brandId} onChange={reset(setBrandId)} clearable w={170} />
          <Checkbox label="Mine only" checked={mine} onChange={(e) => reset(setMine)(e.currentTarget.checked)} />
        </Group>
        <Table.ScrollContainer minWidth={900}>
          <Table highlightOnHover verticalSpacing="xs">
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Current activity</Table.Th>
                <Table.Th>Type</Table.Th>
                <Table.Th>Status</Table.Th>
                <Table.Th>Owner</Table.Th>
                <Table.Th>Received</Table.Th>
                <Table.Th>Answer by</Table.Th>
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {data?.items.map((i) => (
                <Table.Tr key={i.id} className="clickable-row" onClick={() => nav(`/current-activities/${i.id}`)}>
                  <Table.Td>
                    <Group gap={6} wrap="nowrap">
                      <Text size="sm" fw={500} lineClamp={1}>
                        {i.title}
                      </Text>
                      <PriorityBadge priority={i.priority} />
                      {i.opportunity_id && (
                        <Tooltip label="Converted into an opportunity">
                          <IconTargetArrow size={15} color="var(--mantine-color-teal-6)" />
                        </Tooltip>
                      )}
                    </Group>
                    <Text size="xs" c="dimmed" lineClamp={1}>
                      {[i.account?.name, i.contact?.full_name, i.referring_platform ? `via ${i.referring_platform.name}` : null, i.brand?.name].filter(Boolean).join(' · ') || '—'}
                    </Text>
                  </Table.Td>
                  <Table.Td>{INQUIRY_KINDS[i.kind] ?? i.kind}</Table.Td>
                  <Table.Td>
                    <StatusBadge status={i.status} />
                  </Table.Td>
                  <Table.Td>{i.owner?.full_name}</Table.Td>
                  <Table.Td>{fmtDate(i.received_on)}</Table.Td>
                  <Table.Td>
                    <Text size="sm" c={i.overdue ? 'red' : undefined} fw={i.overdue ? 600 : undefined}>
                      {i.due_on ? fmtDate(i.due_on) : '—'}
                    </Text>
                  </Table.Td>
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
        {data && !data.items.length && (
          <Text c="dimmed" size="sm" p="md">
            {status === 'open' ? 'Nothing open. Add a query or RFI with “New current activity”.' : 'Nothing to show.'}
          </Text>
        )}
        <Group px="sm" pb="sm" display="block">
          <Pager page={page} total={data?.total ?? 0} pageSize={50} onChange={setPage} />
        </Group>
      </Card>
      <InquiryFormModal opened={adding} onClose={() => setAdding(false)} onSaved={(i) => nav(`/current-activities/${i.id}`)} />
    </>
  )
}
