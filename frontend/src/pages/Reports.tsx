import { Anchor, Badge, Button, Card, Group, Table, Text, Tooltip } from '@mantine/core'
import { IconPlus } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import dayjs from 'dayjs'
import { Link, useNavigate } from 'react-router-dom'
import { api } from '../api'
import { useAuth } from '../auth'
import { PageHeader } from '../components/common'

export interface ReportRow {
  id: number
  name: string
  description: string | null
  owner_id: number | null
  owner: string | null
  shared: boolean
  period: string
  brand_id: number | null
  owner_ids: number[]
  sections: { key: string; options: Record<string, unknown> }[]
  timezone: string
  frequency: string
  weekday: number | null
  month_day: number | null
  hour: number
  recipient_ids: number[]
  recipients: { id: number; full_name: string; email: string }[]
  attach_pdf: boolean
  attach_xlsx: boolean
  enabled: boolean
  next_run_at: string | null
  last_sent_at: string | null
  last_error: string | null
  editable?: boolean
}
export interface Catalog {
  categories: string[]
  sections: Record<string, { category: string; title: string; description: string; options: Record<string, OptionSpec> }>
  periods: Record<string, string>
  frequencies: Record<string, string>
}
export interface OptionSpec {
  type: 'multi' | 'int' | 'bool' | 'choice'
  label: string
  default: unknown
  choices?: Record<string, string>
  min?: number
  max?: number
}
export const useReportCatalog = () => useQuery({ queryKey: ['report-catalog'], queryFn: () => api<Catalog>('/reports/catalog'), staleTime: Infinity })
const DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday']

export function scheduleText(r: ReportRow) {
  const at = `${String(r.hour).padStart(2, '0')}:00`
  switch (r.frequency) {
    case 'daily':
      return `Every day at ${at}`
    case 'weekdays':
      return `Weekdays at ${at}`
    case 'weekly':
      return `${DAYS[r.weekday ?? 0]}s at ${at}`
    case 'monthly':
      return `Monthly on day ${r.month_day ?? 1} at ${at}`
    default:
      return 'Not scheduled'
  }
}

export default function Reports() {
  const nav = useNavigate()
  const { canWrite } = useAuth()
  const { data: cat } = useReportCatalog()
  const { data } = useQuery({ queryKey: ['reports'], queryFn: () => api<ReportRow[]>('/reports') })
  return (
    <>
      <PageHeader
        title="Reports"
        help="reports"
        subtitle="Build a report from the sections you need, download it, or have it emailed on a schedule"
        actions={
          canWrite && (
            <Button leftSection={<IconPlus size={16} />} component={Link} to="/reports/new">
              New report
            </Button>
          )
        }
      />
      <Card withBorder p={0}>
        <Table highlightOnHover verticalSpacing="sm">
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Report</Table.Th>
              <Table.Th>Sections</Table.Th>
              <Table.Th>Period</Table.Th>
              <Table.Th>Schedule</Table.Th>
              <Table.Th>Last sent</Table.Th>
              <Table.Th>Owner</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {data?.length === 0 && (
              <Table.Tr>
                <Table.Td colSpan={6}>
                  <Text c="dimmed" size="sm" p="sm">
                    No report yet. {canWrite && <Anchor component={Link} to="/reports/new">Create one</Anchor>}: pick sections (activities, pipeline, renewals, accounts), a period and filters; then download it or have it emailed every week.
                  </Text>
                </Table.Td>
              </Table.Tr>
            )}
            {data?.map((r) => (
              <Table.Tr key={r.id} className="clickable-row" onClick={() => nav(`/reports/${r.id}`)}>
                <Table.Td>
                  <Text fw={600} size="sm">
                    {r.name}
                    {r.shared && (
                      <Badge size="xs" variant="light" ml={6}>
                        shared
                      </Badge>
                    )}
                  </Text>
                  {r.description && (
                    <Text size="xs" c="dimmed" lineClamp={1}>
                      {r.description}
                    </Text>
                  )}
                </Table.Td>
                <Table.Td>
                  <Text size="xs" lineClamp={2}>
                    {r.sections.map((s) => cat?.sections[s.key]?.title ?? s.key).join(', ')}
                  </Text>
                </Table.Td>
                <Table.Td>
                  <Text size="sm">{cat?.periods[r.period] ?? r.period}</Text>
                </Table.Td>
                <Table.Td>
                  <Text size="sm">{r.enabled ? scheduleText(r) : 'Paused'}</Text>
                  {r.frequency !== 'none' && r.enabled && (
                    <Text size="xs" c="dimmed">
                      to {r.recipients.map((u) => u.full_name).join(', ') || 'nobody'}
                    </Text>
                  )}
                </Table.Td>
                <Table.Td>
                  {r.last_error ? (
                    <Tooltip label={r.last_error} multiline w={300}>
                      <Badge color="red" variant="light">
                        failed
                      </Badge>
                    </Tooltip>
                  ) : (
                    <Text size="sm">{r.last_sent_at ? dayjs(r.last_sent_at).format('D MMM YYYY HH:mm') : '—'}</Text>
                  )}
                </Table.Td>
                <Table.Td>
                  <Text size="sm">{r.owner}</Text>
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Card>
      <Group mt="xs">
        <Text size="xs" c="dimmed">
          Scheduled reports are emailed to CRM users only, with the report as PDF and Excel attached.
        </Text>
      </Group>
    </>
  )
}
