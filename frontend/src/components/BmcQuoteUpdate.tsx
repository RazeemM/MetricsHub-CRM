import { Alert, Badge, Button, Checkbox, Group, Modal, Radio, ScrollArea, Stack, Switch, Table, Text, Textarea, Title } from '@mantine/core'
import { IconAlertTriangle, IconClipboardText } from '@tabler/icons-react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { api } from '../api'
import { fmtDate, money2 } from '../labels'
import type { DraftLine } from './LineItemsEditor'

type Num = string | number

interface QuoteLines {
  quote_number: string | null
  customer: string | null
  currency: string
  line_count: number
  quote_total: Num
  sentry_lines: { index: number; revenue_type: string; name: string; quantity: Num; start: string; end: string; term_months: number; total_charge: Num; skip: boolean; suggested_skip: boolean }[]
  line_items: { name: string; description: string | null; quantity: Num; unit_price: Num | null; discount_pct: Num; term_months: number | null; billing_type: 'recurring' | 'one_time' | null; unit: string | null; fixed_total: Num | null }[]
  contract_start: string
  contract_end: string
  term_months: number
  total: Num
  comparison: { product: string; current_name: string | null; current_quantity: Num | null; current_value: Num | null; quote_quantity: Num | null; quote_value: Num | null; change: 'same' | 'changed' | 'new' | 'not_in_quote' }[]
  warnings: string[]
  note: string
}

export interface QuoteUpdate {
  lines: DraftLine[]
  replace: boolean
  contract_start: string | null
  term_months: number | null
  note: string
}

const CHANGE: Record<string, { label: string; color: string }> = {
  same: { label: 'Unchanged', color: 'gray' },
  changed: { label: 'Changed', color: 'blue' },
  new: { label: 'New line', color: 'teal' },
  not_in_quote: { label: 'Not in the quote', color: 'orange' },
}
const qty = (v: Num | null) => (v === null || v === undefined ? '—' : Number(v).toLocaleString())

/** Paste a BMC quote approval email and put its Sentry lines, contract start and period into the opportunity form. */
export function BmcQuoteUpdate({ opened, onClose, opportunityId, onApply }: { opened: boolean; onClose: () => void; opportunityId: number | null; onApply: (u: QuoteUpdate) => void }) {
  const [text, setText] = useState('')
  const [submitted, setSubmitted] = useState<string | null>(null)
  const [skip, setSkip] = useState<number[] | null>(null)
  const [combine, setCombine] = useState(true)
  const [replace, setReplace] = useState('replace')
  const [dates, setDates] = useState(true)
  const body = { text: submitted, opportunity_id: opportunityId, skip, combine }
  const { data, error, isFetching } = useQuery({
    queryKey: ['bmc-quote-lines', body],
    queryFn: () => api<QuoteLines>('/opportunities/bmc-quote/lines', { method: 'POST', body }),
    enabled: !!submitted,
    placeholderData: keepPreviousData,
    retry: false,
    staleTime: Infinity,
  })
  const close = () => {
    setText('')
    setSubmitted(null)
    setSkip(null)
    onClose()
  }
  const skipped = new Set(data?.sentry_lines.filter((l) => l.skip).map((l) => l.index) ?? [])
  const toggle = (i: number) => {
    const next = new Set(skipped)
    if (next.has(i)) next.delete(i)
    else next.add(i)
    setSkip([...next])
  }
  const apply = () => {
    if (!data) return
    onApply({
      lines: data.line_items.map((l, n) => ({
        key: `quote-${Date.now()}-${n}`,
        product_id: null,
        name: l.name,
        description: l.description,
        billing_type: l.billing_type ?? 'recurring',
        unit: l.unit,
        quantity: Number(l.quantity),
        unit_price: Number(l.unit_price ?? 0),
        discount_pct: Number(l.discount_pct ?? 0),
        term_months: l.term_months,
        fixed_total: l.fixed_total === null ? null : Number(l.fixed_total),
      })),
      replace: replace === 'replace',
      contract_start: dates ? data.contract_start : null,
      term_months: dates ? data.term_months : null,
      note: data.note,
    })
    close()
  }
  const err = error instanceof Error ? error.message : null

  return (
    <Modal opened={opened} onClose={close} title="Update from a BMC quote" size="xl">
      {!submitted || (err && !data) ? (
        <Stack>
          <Text size="sm" c="dimmed">
            Paste the whole quote approval email (from Outlook, a browser or a PDF). The Sentry product lines replace or join this opportunity&apos;s lines, with their quantities, periods and total charges. Nothing is saved until you click Save.
          </Text>
          {err && (
            <Alert color="red" icon={<IconAlertTriangle size={18} />}>
              {err}
            </Alert>
          )}
          <Textarea placeholder="APPROVAL REQUIRED : Quote Number 'Q…' … Product Details - General Information …" autosize minRows={10} maxRows={18} value={text} onChange={(e) => setText(e.target.value)} styles={{ input: { fontFamily: 'monospace', fontSize: 12 } }} data-autofocus />
          <Group justify="flex-end">
            <Button variant="default" onClick={close}>
              Cancel
            </Button>
            <Button leftSection={<IconClipboardText size={16} />} disabled={!text.trim()} loading={isFetching} onClick={() => { setSkip(null); setSubmitted(text) }}>
              Read the quote
            </Button>
          </Group>
        </Stack>
      ) : !data ? (
        <Text c="dimmed">Reading the quote…</Text>
      ) : (
        <Stack>
          <Text size="sm">
            Quote <b>{data.quote_number ?? '(no number)'}</b>
            {data.customer ? ` for ${data.customer}` : ''}: {data.sentry_lines.length} Sentry lines of {data.line_count}. Selected: <b>{money2(data.total, data.currency)}</b>, {fmtDate(data.contract_start)} to {fmtDate(data.contract_end)} ({data.term_months} months).
          </Text>
          {data.warnings.map((w) => (
            <Alert key={w} color="orange" icon={<IconAlertTriangle size={18} />}>
              {w}
            </Alert>
          ))}
          {err && <Alert color="red">{err}</Alert>}

          {data.comparison.length > 0 && (
            <>
              <Title order={6}>Compared with this opportunity</Title>
              <Table fz="sm" withTableBorder>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Product</Table.Th>
                    <Table.Th ta="right">Quantity now</Table.Th>
                    <Table.Th ta="right">In the quote</Table.Th>
                    <Table.Th ta="right">Value now</Table.Th>
                    <Table.Th ta="right">In the quote</Table.Th>
                    <Table.Th />
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {data.comparison.map((c) => (
                    <Table.Tr key={`${c.product}-${c.change}`}>
                      <Table.Td>
                        {c.product}
                        {c.current_name && c.current_name !== c.product && c.change !== 'not_in_quote' && (
                          <Text size="xs" c="dimmed">
                            now: {c.current_name}
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td ta="right">{qty(c.current_quantity)}</Table.Td>
                      <Table.Td ta="right" fw={c.change === 'changed' && Number(c.current_quantity) !== Number(c.quote_quantity) ? 700 : undefined}>
                        {qty(c.quote_quantity)}
                      </Table.Td>
                      <Table.Td ta="right">{c.current_value === null ? '—' : money2(c.current_value, data.currency)}</Table.Td>
                      <Table.Td ta="right">{c.quote_value === null ? '—' : money2(c.quote_value, data.currency)}</Table.Td>
                      <Table.Td style={{ whiteSpace: 'nowrap' }}>
                        <Badge size="xs" variant="light" color={CHANGE[c.change].color} maw="none" style={{ overflow: 'visible' }}>
                          {CHANGE[c.change].label}
                        </Badge>
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </>
          )}

          <Group justify="space-between">
            <Title order={6}>Sentry lines in the quote</Title>
            <Switch size="sm" label="Combine repeated products (quote split per entity)" checked={combine} onChange={(e) => setCombine(e.currentTarget.checked)} />
          </Group>
          <Text size="xs" c="dimmed">
            Licence lines of perpetual products at no charge are left out: the customer owns them, and their Support lines are what renews. Tick them to keep them.
          </Text>
          <ScrollArea.Autosize mah={280}>
            <Table fz="xs" withTableBorder stickyHeader>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th />
                  <Table.Th>Type</Table.Th>
                  <Table.Th>Product</Table.Th>
                  <Table.Th ta="right">Qty</Table.Th>
                  <Table.Th>Period</Table.Th>
                  <Table.Th ta="right">Total charge</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {data.sentry_lines.map((l) => (
                  <Table.Tr key={l.index} style={{ opacity: l.skip ? 0.5 : 1 }}>
                    <Table.Td>
                      <Checkbox size="xs" checked={!l.skip} onChange={() => toggle(l.index)} aria-label={`Keep ${l.name}`} />
                    </Table.Td>
                    <Table.Td>{l.revenue_type}</Table.Td>
                    <Table.Td>{l.name}</Table.Td>
                    <Table.Td ta="right">{qty(l.quantity)}</Table.Td>
                    <Table.Td>
                      {fmtDate(l.start)} – {fmtDate(l.end)}
                    </Table.Td>
                    <Table.Td ta="right">{money2(l.total_charge, data.currency)}</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </ScrollArea.Autosize>

          <Radio.Group value={replace} onChange={setReplace} label="The opportunity's lines">
            <Group mt={4}>
              <Radio value="replace" label={`Replace them with the quote's ${data.line_items.length} line(s)`} />
              <Radio value="add" label="Keep them and add the quote's lines" />
            </Group>
          </Radio.Group>
          <Checkbox label={`Set the contract start to ${fmtDate(data.contract_start)} and the period to ${data.term_months} months`} checked={dates} onChange={(e) => setDates(e.currentTarget.checked)} />
          <Group justify="space-between">
            <Button variant="subtle" onClick={() => setSubmitted(null)}>
              Paste another quote
            </Button>
            <Group>
              <Button variant="default" onClick={close}>
                Cancel
              </Button>
              <Button onClick={apply} loading={isFetching}>
                Apply to the opportunity
              </Button>
            </Group>
          </Group>
        </Stack>
      )}
    </Modal>
  )
}
