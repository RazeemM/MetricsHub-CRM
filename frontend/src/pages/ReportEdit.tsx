import { ActionIcon, Alert, Badge, Button, Card, Checkbox, Grid, Group, MultiSelect, NumberInput, SegmentedControl, Select, SimpleGrid, Stack, Switch, Table, Text, Textarea, TextInput, Title, Tooltip } from '@mantine/core'
import { modals } from '@mantine/modals'
import { notifications } from '@mantine/notifications'
import { IconArrowDown, IconArrowUp, IconDownload, IconMail, IconRefresh, IconSend, IconTrash } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import dayjs from 'dayjs'
import { useEffect, useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { api, download, downloadPost } from '../api'
import { useAuth } from '../auth'
import { PageHeader } from '../components/common'
import { useApiMutation, useBrands, useUsers } from '../hooks'
import { type OptionSpec, type ReportRow, scheduleText, useReportCatalog } from './Reports'

type Section = { key: string; options: Record<string, unknown> }
interface Form {
  name: string
  description: string
  period: string
  brand_id: number | null
  owner_ids: number[]
  sections: Section[]
  timezone: string
  shared: boolean
  frequency: string
  weekday: number | null
  month_day: number | null
  hour: number
  recipient_ids: number[]
  attach_pdf: boolean
  attach_xlsx: boolean
  enabled: boolean
}
const browserTz = () => Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
const zones = (() => {
  try {
    return (Intl as unknown as { supportedValuesOf: (k: string) => string[] }).supportedValuesOf('timeZone')
  } catch {
    return ['UTC', 'Europe/Paris', 'Europe/London', 'Asia/Kolkata', 'Asia/Dubai', 'America/New_York']
  }
})()
const DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']
const STARTERS: Record<string, { name: string; sections: string[]; period: string }> = {
  weekly: { name: 'Weekly sales activity', period: 'previous_week', sections: ['activity_by_user', 'activity_feed', 'won_lost', 'new_opportunities', 'closing_soon'] },
  pipeline: { name: 'Pipeline review', period: 'last_30_days', sections: ['pipeline_by_stage', 'pipeline_by_platform', 'closing_soon', 'stalled_deals'] },
  renewals: { name: 'Renewals watch', period: 'last_30_days', sections: ['licence_renewals', 'subscriptions_ending', 'renewal_pipeline', 'lapsed_licences'] },
}

function empty(): Form {
  return {
    name: '', description: '', period: 'last_7_days', brand_id: null, owner_ids: [], sections: [], timezone: browserTz(),
    shared: false, frequency: 'none', weekday: 0, month_day: 1, hour: 8, recipient_ids: [], attach_pdf: true, attach_xlsx: true, enabled: true,
  }
}
const KEYS = Object.keys(empty()) as (keyof Form)[]
const formOf = (r: ReportRow): Form =>
  Object.fromEntries(KEYS.map((k) => [k, k === 'description' ? (r.description ?? '') : k === 'weekday' ? (r.weekday ?? 0) : k === 'month_day' ? (r.month_day ?? 1) : r[k as keyof ReportRow]])) as unknown as Form

function OptionInput({ spec, value, onChange }: { spec: OptionSpec; value: unknown; onChange: (v: unknown) => void }) {
  const v = value ?? spec.default
  if (spec.type === 'multi')
    return (
      <Checkbox.Group label={spec.label} value={(v as string[]) ?? []} onChange={onChange}>
        <SimpleGrid cols={{ base: 1, sm: 2 }} spacing={4} mt={4}>
          {Object.entries(spec.choices ?? {}).map(([k, l]) => (
            <Checkbox key={k} size="xs" value={k} label={l} />
          ))}
        </SimpleGrid>
      </Checkbox.Group>
    )
  if (spec.type === 'int') return <NumberInput size="xs" label={spec.label} value={v as number} min={spec.min} max={spec.max} onChange={(x) => onChange(Number(x) || spec.default)} w={160} />
  if (spec.type === 'bool') return <Switch size="xs" label={spec.label} checked={!!v} onChange={(e) => onChange(e.currentTarget.checked)} />
  return <SegmentedControl size="xs" value={String(v)} onChange={onChange} data={Object.entries(spec.choices ?? {}).map(([value, label]) => ({ value, label }))} />
}

export default function ReportEdit() {
  const params = useParams()
  const id = params.id && params.id !== 'new' ? Number(params.id) : null
  const nav = useNavigate()
  const { canWrite } = useAuth()
  const { data: cat } = useReportCatalog()
  const { data: brands } = useBrands()
  const { data: users } = useUsers()
  const { data: existing } = useQuery({ queryKey: ['report', id], queryFn: () => api<ReportRow>(`/reports/${id}`), enabled: !!id })
  const [f, setF] = useState<Form | null>(null)
  const [preview, setPreview] = useState<{ html: string; css: string; period: string } | null>(null)
  const [previewing, setPreviewing] = useState(false)
  const { data: runs } = useQuery({
    queryKey: ['report-runs', id],
    queryFn: () => api<{ id: number; at: string; trigger: string; status: string; recipients: string[]; error: string | null; by: string | null }[]>(`/reports/${id}/runs`),
    enabled: !!id,
  })

  useEffect(() => {
    if (f) return
    if (id && existing) {
      setF(formOf(existing))
    } else if (!id && cat) {
      setF({ ...empty(), name: 'Weekly sales activity', period: 'previous_week', sections: STARTERS.weekly.sections.map((key) => ({ key, options: {} })) })
    }
  }, [id, existing, cat, f])

  const editable = !id || !!existing?.editable
  const set = <K extends keyof Form>(k: K) => (v: Form[K]) => setF((s) => (s ? { ...s, [k]: v } : s))
  const definition = useMemo(
    () => (f ? { name: f.name || 'Report', description: f.description || null, period: f.period, brand_id: f.brand_id, owner_ids: f.owner_ids, sections: f.sections, timezone: f.timezone } : null),
    [f],
  )
  const refresh = async () => {
    if (!definition || !definition.sections.length) return
    setPreviewing(true)
    try {
      setPreview(await api('/reports/preview', { method: 'POST', body: definition }))
    } catch (e) {
      notifications.show({ color: 'red', message: e instanceof Error ? e.message : 'Preview failed' })
    } finally {
      setPreviewing(false)
    }
  }
  useEffect(() => {
    const t = setTimeout(refresh, 600) // live preview as the definition changes
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [JSON.stringify(definition)])

  const save = useApiMutation((body: Form) => (id ? api<ReportRow>(`/reports/${id}`, { method: 'PUT', body }) : api<ReportRow>('/reports', { method: 'POST', body })), {
    invalidate: [['reports'], ['report'], ['report-runs']],
    success: 'Report saved',
    onSuccess: (r) => {
      if (!id) nav(`/reports/${r.id}`, { replace: true })
      else setF(null)
    },
  })
  const send = useApiMutation((test: boolean) => api<{ sent_to: string[] }>(`/reports/${id}/send`, { method: 'POST', body: { test } }), {
    invalidate: [['report-runs'], ['reports'], ['report']],
    onSuccess: (r) => notifications.show({ color: 'teal', message: `Sent to ${r.sent_to.join(', ')}` }),
  })
  const remove = useApiMutation(() => api(`/reports/${id}`, { method: 'DELETE' }), { invalidate: [['reports']], success: 'Report deleted', onSuccess: () => nav('/reports') })
  const dl = async (format: 'pdf' | 'xlsx') => {
    try {
      if (id && existing && !dirty) await download(`/reports/${id}/download`, { format })
      else await downloadPost('/reports/download', definition, { format })
    } catch (e) {
      notifications.show({ color: 'red', message: e instanceof Error ? e.message : 'Download failed' })
    }
  }

  if (!f || !cat)
    return (
      <Text c="dimmed" p="md">
        Loading…
      </Text>
    )
  const dirty = !!existing && JSON.stringify(formOf(existing)) !== JSON.stringify(f)
  const chosen = new Map(f.sections.map((s, i) => [s.key, i]))
  const toggle = (key: string, on: boolean) => set('sections')(on ? [...f.sections, { key, options: {} }] : f.sections.filter((s) => s.key !== key))
  const move = (i: number, d: number) => {
    const s = [...f.sections]
    const [x] = s.splice(i, 1)
    s.splice(i + d, 0, x)
    set('sections')(s)
  }
  const setOpt = (key: string, opt: string, v: unknown) => set('sections')(f.sections.map((s) => (s.key === key ? { ...s, options: { ...s.options, [opt]: v } } : s)))
  const activeUsers = (users ?? []).filter((u) => u.is_active).map((u) => ({ value: String(u.id), label: u.full_name }))
  const submit = () => {
    if (!f.name.trim()) return notifications.show({ color: 'red', message: 'Give the report a name' })
    if (!f.sections.length) return notifications.show({ color: 'red', message: 'Pick at least one section' })
    if (f.frequency !== 'none' && !f.recipient_ids.length) return notifications.show({ color: 'red', message: 'Pick who receives the scheduled email' })
    save.mutate(f)
  }

  return (
    <>
      <PageHeader
        title={id ? f.name || 'Report' : 'New report'}
        help="reports"
        subtitle={id && existing ? `${existing.enabled ? scheduleText(existing) : 'Paused'}${existing.owner ? ` · by ${existing.owner}` : ''}` : 'Pick the sections and options; the preview updates as you go'}
        actions={
          <>
            <Button variant="default" leftSection={<IconDownload size={16} />} onClick={() => dl('pdf')} disabled={!f.sections.length}>
              PDF
            </Button>
            <Button variant="default" leftSection={<IconDownload size={16} />} onClick={() => dl('xlsx')} disabled={!f.sections.length}>
              Excel
            </Button>
            {id && canWrite && (
              <Tooltip label={dirty ? 'Save first' : 'Email it to me only'}>
                <Button variant="default" leftSection={<IconMail size={16} />} disabled={dirty} loading={send.isPending && send.variables === true} onClick={() => send.mutate(true)}>
                  Send me a test
                </Button>
              </Tooltip>
            )}
            {id && editable && (
              <Button
                variant="default"
                leftSection={<IconSend size={16} />}
                disabled={dirty || !existing?.recipients.length}
                loading={send.isPending && send.variables === false}
                onClick={() =>
                  modals.openConfirmModal({
                    title: 'Send the report now?',
                    children: <Text size="sm">To {existing?.recipients.map((u) => u.full_name).join(', ')}.</Text>,
                    labels: { confirm: 'Send', cancel: 'Cancel' },
                    onConfirm: () => send.mutate(false),
                  })
                }
              >
                Send now
              </Button>
            )}
            {editable && canWrite && (
              <Button onClick={submit} loading={save.isPending}>
                Save
              </Button>
            )}
          </>
        }
      />
      {existing?.last_error && (
        <Alert color="red" variant="light" mb="md" title="The last scheduled send failed">
          {existing.last_error}
        </Alert>
      )}
      <Grid>
        <Grid.Col span={{ base: 12, lg: 5 }}>
          <Stack>
            <Card withBorder>
              <Stack gap="sm">
                <TextInput label="Name" required value={f.name} onChange={(e) => set('name')(e.target.value)} disabled={!editable} />
                <Textarea label="Description" placeholder="Shown at the top of the report" autosize minRows={1} value={f.description} onChange={(e) => set('description')(e.target.value)} disabled={!editable} />
                {!id && (
                  <Group gap={6}>
                    <Text size="xs" c="dimmed">
                      Start from:
                    </Text>
                    {Object.entries(STARTERS).map(([k, s]) => (
                      <Button key={k} size="compact-xs" variant="light" onClick={() => setF({ ...f, name: s.name, period: s.period, sections: s.sections.map((key) => ({ key, options: {} })) })}>
                        {s.name}
                      </Button>
                    ))}
                  </Group>
                )}
                <SimpleGrid cols={{ base: 1, sm: 2 }}>
                  <Select label="Period" description="For activities, new and closed deals" data={Object.entries(cat.periods).map(([value, label]) => ({ value, label }))} value={f.period} onChange={(v) => set('period')(v ?? 'last_7_days')} allowDeselect={false} disabled={!editable} />
                  <Select label="Brand" data={(brands ?? []).map((b) => ({ value: String(b.id), label: b.name }))} value={f.brand_id ? String(f.brand_id) : null} onChange={(v) => set('brand_id')(v ? Number(v) : null)} clearable placeholder="Both brands" disabled={!editable} />
                </SimpleGrid>
                <MultiSelect label="Only these people" description="Their deals, activities, accounts and current activities" data={activeUsers} value={f.owner_ids.map(String)} onChange={(v) => set('owner_ids')(v.map(Number))} clearable searchable placeholder="Everyone" disabled={!editable} />
              </Stack>
            </Card>

            <Card withBorder>
              <Title order={5} mb={4}>
                Sections
              </Title>
              <Text size="xs" c="dimmed" mb="sm">
                Tick what the report shows; the chosen sections appear in this order (arrows to reorder).
              </Text>
              {f.sections.length > 0 && (
                <Stack gap={6} mb="md">
                  {f.sections.map((s, i) => {
                    const meta = cat.sections[s.key]
                    return (
                      <Card key={s.key} withBorder p="xs" bg="var(--mantine-color-default-hover)">
                        <Group justify="space-between" wrap="nowrap">
                          <Text size="sm" fw={600}>
                            {i + 1}. {meta?.title}
                          </Text>
                          {editable && (
                            <Group gap={2} wrap="nowrap">
                              <ActionIcon size="sm" variant="subtle" disabled={i === 0} onClick={() => move(i, -1)} aria-label="Up">
                                <IconArrowUp size={14} />
                              </ActionIcon>
                              <ActionIcon size="sm" variant="subtle" disabled={i === f.sections.length - 1} onClick={() => move(i, 1)} aria-label="Down">
                                <IconArrowDown size={14} />
                              </ActionIcon>
                              <ActionIcon size="sm" variant="subtle" color="red" onClick={() => toggle(s.key, false)} aria-label="Remove">
                                <IconTrash size={14} />
                              </ActionIcon>
                            </Group>
                          )}
                        </Group>
                        {Object.keys(meta?.options ?? {}).length > 0 && (
                          <Stack gap={6} mt={6}>
                            {Object.entries(meta.options).map(([opt, spec]) => (
                              <OptionInput key={opt} spec={spec} value={s.options[opt]} onChange={(v) => editable && setOpt(s.key, opt, v)} />
                            ))}
                          </Stack>
                        )}
                      </Card>
                    )
                  })}
                </Stack>
              )}
              <Stack gap="sm">
                {cat.categories.map((c) => (
                  <div key={c}>
                    <Text size="xs" fw={700} c="dimmed" tt="uppercase" mb={4}>
                      {c}
                    </Text>
                    <SimpleGrid cols={{ base: 1, sm: 2 }} spacing={4}>
                      {Object.entries(cat.sections)
                        .filter(([, m]) => m.category === c)
                        .map(([key, m]) => (
                          <Tooltip key={key} label={m.description} multiline w={280} openDelay={300}>
                            <Checkbox size="sm" label={m.title} checked={chosen.has(key)} onChange={(e) => toggle(key, e.currentTarget.checked)} disabled={!editable} />
                          </Tooltip>
                        ))}
                    </SimpleGrid>
                  </div>
                ))}
              </Stack>
            </Card>

            <Card withBorder>
              <Title order={5} mb="sm">
                Email it automatically
              </Title>
              <Stack gap="sm">
                <SimpleGrid cols={{ base: 1, sm: 2 }}>
                  <Select label="How often" data={Object.entries(cat.frequencies).map(([value, label]) => ({ value, label }))} value={f.frequency} onChange={(v) => set('frequency')(v ?? 'none')} allowDeselect={false} disabled={!editable} />
                  {f.frequency === 'weekly' && <Select label="On" data={DAYS.map((d, i) => ({ value: String(i), label: d }))} value={String(f.weekday ?? 0)} onChange={(v) => set('weekday')(Number(v))} allowDeselect={false} disabled={!editable} />}
                  {f.frequency === 'monthly' && <NumberInput label="On day" description="The month's last day when shorter" min={1} max={31} value={f.month_day ?? 1} onChange={(v) => set('month_day')(Number(v) || 1)} disabled={!editable} />}
                  {f.frequency !== 'none' && <Select label="At" data={Array.from({ length: 24 }, (_, h) => ({ value: String(h), label: `${String(h).padStart(2, '0')}:00` }))} value={String(f.hour)} onChange={(v) => set('hour')(Number(v))} allowDeselect={false} disabled={!editable} />}
                  <Select label="Time zone" description="For the schedule and the period" searchable data={zones} value={f.timezone} onChange={(v) => set('timezone')(v ?? browserTz())} allowDeselect={false} disabled={!editable} />
                </SimpleGrid>
                {f.frequency !== 'none' && (
                  <>
                    <MultiSelect label="Send to" description="CRM users only" data={activeUsers} value={f.recipient_ids.map(String)} onChange={(v) => set('recipient_ids')(v.map(Number))} searchable required disabled={!editable} />
                    <Group>
                      <Checkbox label="Attach the PDF" checked={f.attach_pdf} onChange={(e) => set('attach_pdf')(e.currentTarget.checked)} disabled={!editable} />
                      <Checkbox label="Attach the Excel file" checked={f.attach_xlsx} onChange={(e) => set('attach_xlsx')(e.currentTarget.checked)} disabled={!editable} />
                    </Group>
                    <Switch label="Schedule active" checked={f.enabled} onChange={(e) => set('enabled')(e.currentTarget.checked)} disabled={!editable} />
                  </>
                )}
                <Switch label="Share with everyone (they can view, download and get a test; only you edit)" checked={f.shared} onChange={(e) => set('shared')(e.currentTarget.checked)} disabled={!editable} />
                {existing?.next_run_at && existing.enabled && (
                  <Text size="xs" c="dimmed">
                    Next send: {dayjs(existing.next_run_at).format('ddd D MMM YYYY HH:mm')} (your time)
                  </Text>
                )}
              </Stack>
            </Card>

            {id && editable && (
              <Group>
                <Button
                  variant="subtle"
                  color="red"
                  leftSection={<IconTrash size={16} />}
                  onClick={() =>
                    modals.openConfirmModal({
                      title: 'Delete this report?',
                      children: <Text size="sm">Its schedule stops. Reports already emailed are not affected.</Text>,
                      labels: { confirm: 'Delete', cancel: 'Cancel' },
                      confirmProps: { color: 'red' },
                      onConfirm: () => remove.mutate(undefined),
                    })
                  }
                >
                  Delete report
                </Button>
              </Group>
            )}

            {!!runs?.length && (
              <Card withBorder>
                <Title order={6} mb="xs">
                  Sent
                </Title>
                <Table fz="xs" verticalSpacing={3}>
                  <Table.Tbody>
                    {runs.map((r) => (
                      <Table.Tr key={r.id}>
                        <Table.Td>{dayjs(r.at).format('D MMM YYYY HH:mm')}</Table.Td>
                        <Table.Td>{r.trigger === 'schedule' ? 'scheduled' : r.trigger === 'test' ? `test (${r.by})` : `by ${r.by}`}</Table.Td>
                        <Table.Td>
                          {r.status === 'sent' ? (
                            <Badge size="xs" color="green" variant="light">
                              sent
                            </Badge>
                          ) : (
                            <Tooltip label={r.error} multiline w={300}>
                              <Badge size="xs" color="red" variant="light">
                                failed
                              </Badge>
                            </Tooltip>
                          )}
                        </Table.Td>
                        <Table.Td>{r.recipients.join(', ')}</Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </Card>
            )}
          </Stack>
        </Grid.Col>
        <Grid.Col span={{ base: 12, lg: 7 }}>
          <Card withBorder p={0} style={{ position: 'sticky', top: 70 }}>
            <Group justify="space-between" p="xs" style={{ borderBottom: '1px solid var(--mantine-color-default-border)' }}>
              <Text size="sm" fw={600}>
                Preview {preview ? `· ${preview.period}` : ''}
              </Text>
              <Button size="compact-xs" variant="subtle" leftSection={<IconRefresh size={12} />} loading={previewing} onClick={refresh}>
                Refresh
              </Button>
            </Group>
            {f.sections.length === 0 ? (
              <Text c="dimmed" p="md" size="sm">
                Tick at least one section.
              </Text>
            ) : (
              <iframe
                title="Report preview"
                sandbox=""
                style={{ width: '100%', height: 'calc(100vh - 170px)', border: 0, background: 'white' }}
                srcDoc={preview ? `<!DOCTYPE html><html><head><meta charset="utf-8"><base target="_blank"><style>${preview.css} body{margin:16px}</style></head><body>${preview.html}</body></html>` : ''}
              />
            )}
          </Card>
        </Grid.Col>
      </Grid>
    </>
  )
}
