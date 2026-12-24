import { ActionIcon, Alert, Badge, Button, Card, Group, Modal, Radio, ScrollArea, Stack, Table, Text, Tooltip } from '@mantine/core'
import { IconArrowsExchange, IconGitMerge } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../api'
import { useApiMutation } from '../hooks'
import { ACCOUNT_TYPES, fmtDate } from '../labels'
import type { Account } from '../types'
import { AccountPicker } from './common'

interface DupAccount {
  id: number
  name: string
  account_type: string
  domain: string | null
  country: string | null
  created_at: string
  contacts: number
  opportunities: number
  licence_lines: number
}
export interface DupGroup {
  reasons: string[]
  accounts: DupAccount[]
}
interface Preview {
  keep: { id: number; name: string; counts: Record<string, number> }
  drop: { id: number; name: string; counts: Record<string, number> }
  fields: { field: string; keep: string | number | null; drop: string | number | null }[]
}

const LABEL: Record<string, string> = {
  name: 'Name', account_type: 'Type', domain: 'Domain', website: 'Website', industry: 'Industry', country: 'Country',
  region: 'Region', city: 'City', address: 'Address', phone: 'Phone', vat_number: 'VAT', owner_id: 'Owner',
  parent_id: 'Parent account', notes: 'Notes',
}
const show = (f: string, v: string | number | null) => (v === null || v === '' ? '—' : f === 'account_type' ? (ACCOUNT_TYPES[String(v)] ?? v) : String(v))
const empty = (v: unknown) => v === null || v === undefined || v === ''
const DUP_KEYS = [['accounts'], ['account'], ['account-duplicates'], ['contacts'], ['opportunities'], ['licences'], ['install-base'], ['account-technologies'], ['inquiries']]

/** Merge another account into one: pick the duplicate, which values survive, then everything moves over. */
export function MergeAccountsModal({ opened, onClose, accountId, otherId, onMerged }: { opened: boolean; onClose: () => void; accountId: number; otherId?: number | null; onMerged?: (a: Account) => void }) {
  const nav = useNavigate()
  const [keepId, setKeepId] = useState(accountId)
  const [dropId, setDropId] = useState<number | null>(otherId ?? null)
  const [choice, setChoice] = useState<Record<string, 'keep' | 'drop'>>({})
  useEffect(() => {
    if (opened) {
      setKeepId(accountId)
      setDropId(otherId ?? null)
      setChoice({})
    }
  }, [opened, accountId, otherId])
  const { data: suggestions } = useQuery({
    queryKey: ['account-duplicates', accountId],
    queryFn: () => api<DupGroup[]>('/accounts/duplicates', { params: { account_id: accountId } }),
    enabled: opened && !otherId,
  })
  const { data: pv, error } = useQuery({
    queryKey: ['merge-preview', keepId, dropId],
    queryFn: () => api<Preview>(`/accounts/${keepId}/merge-preview`, { params: { other: dropId! } }),
    enabled: opened && !!dropId && dropId !== keepId,
  })
  const merge = useApiMutation(() => api<Account>(`/accounts/${keepId}/merge`, { method: 'POST', body: { other_id: dropId, fields: choice } }), {
    invalidate: DUP_KEYS,
    success: 'Accounts merged',
    onSuccess: (a) => {
      onClose()
      if (onMerged) onMerged(a)
      else nav(`/accounts/${a.id}`)
    },
  })
  const swap = () => {
    if (!dropId) return
    setKeepId(dropId)
    setDropId(keepId)
    setChoice({})
  }
  const suggested = (suggestions ?? []).flatMap((g) => g.accounts.filter((a) => a.id !== accountId).map((a) => ({ ...a, reasons: g.reasons })))
  const differing = (pv?.fields ?? []).filter((f) => !empty(f.drop) && f.keep !== f.drop)
  const pick = (f: string, v: string | number | null, w: string | number | null) => choice[f] ?? (empty(v) && !empty(w) ? 'drop' : 'keep')
  const moved = Object.entries(pv?.drop.counts ?? {})

  return (
    <Modal opened={opened} onClose={onClose} title="Merge accounts" size="xl">
      <Stack>
        <Text size="sm" c="dimmed">
          Everything linked to the duplicate (contacts, opportunities, licences, install base, activities, current activities, platforms, child accounts) moves to the account you keep, then the duplicate is deleted. Its name is remembered, so later imports with that spelling go to the kept account.
        </Text>
        {!otherId && (
          <AccountPicker
            label="Duplicate to merge"
            value={dropId === keepId ? null : keepId === accountId ? dropId : keepId}
            onChange={(v) => {
              setKeepId(accountId)
              setDropId(v)
              setChoice({})
            }}
            initialLabel={pv ? (keepId === accountId ? pv.drop.name : pv.keep.name) : undefined}
            placeholder="Search the other account"
          />
        )}
        {!dropId && suggested.length > 0 && (
          <div>
            <Text size="xs" fw={600} mb={4}>
              Looks like duplicates
            </Text>
            <Group gap="xs">
              {suggested.map((a) => (
                <Button key={a.id} size="compact-sm" variant="light" onClick={() => setDropId(a.id)}>
                  {a.name}
                  <Text span size="xs" c="dimmed" ml={6}>
                    {a.reasons.join(', ')}
                  </Text>
                </Button>
              ))}
            </Group>
          </div>
        )}
        {error instanceof Error && <Alert color="red">{error.message}</Alert>}
        {pv && (
          <>
            <Group justify="space-between" wrap="nowrap" align="stretch">
              <Card withBorder p="sm" style={{ flex: 1 }}>
                <Text size="xs" c="dimmed" tt="uppercase" fw={600}>
                  Keep
                </Text>
                <Text fw={700}>{pv.keep.name}</Text>
                <Text size="xs" c="dimmed">
                  #{pv.keep.id} · {Object.entries(pv.keep.counts).map(([k, n]) => `${n} ${k}`).join(', ') || 'nothing linked'}
                </Text>
              </Card>
              <Tooltip label="Keep the other one instead">
                <ActionIcon variant="light" size="lg" onClick={swap} style={{ alignSelf: 'center' }} aria-label="Swap">
                  <IconArrowsExchange size={18} />
                </ActionIcon>
              </Tooltip>
              <Card withBorder p="sm" style={{ flex: 1 }}>
                <Text size="xs" c="dimmed" tt="uppercase" fw={600}>
                  Merge and delete
                </Text>
                <Text fw={700}>{pv.drop.name}</Text>
                <Text size="xs" c="dimmed">
                  #{pv.drop.id} · moves: {moved.map(([k, n]) => `${n} ${k}`).join(', ') || 'nothing linked'}
                </Text>
              </Card>
            </Group>
            {differing.length > 0 ? (
              <>
                <Text size="sm" fw={600}>
                  Values that differ: choose which to keep
                </Text>
                <ScrollArea.Autosize mah={300}>
                  <Table fz="sm" withTableBorder verticalSpacing={4}>
                    <Table.Thead>
                      <Table.Tr>
                        <Table.Th w={130}>Field</Table.Th>
                        <Table.Th>{pv.keep.name}</Table.Th>
                        <Table.Th>{pv.drop.name}</Table.Th>
                      </Table.Tr>
                    </Table.Thead>
                    <Table.Tbody>
                      {differing.map((f) => {
                        const value = pick(f.field, f.keep, f.drop)
                        const set = (v: 'keep' | 'drop') => setChoice((c) => ({ ...c, [f.field]: v }))
                        return (
                          <Table.Tr key={f.field}>
                            <Table.Td fw={500}>{LABEL[f.field] ?? f.field}</Table.Td>
                            {(['keep', 'drop'] as const).map((side) => (
                              <Table.Td key={side} style={{ cursor: 'pointer' }} onClick={() => set(side)}>
                                <Radio
                                  size="xs"
                                  checked={value === side}
                                  onChange={() => set(side)}
                                  label={<Text size="sm" style={{ whiteSpace: 'pre-wrap' }} lineClamp={4}>{show(f.field, f[side])}</Text>}
                                />
                              </Table.Td>
                            ))}
                          </Table.Tr>
                        )
                      })}
                    </Table.Tbody>
                  </Table>
                </ScrollArea.Autosize>
                {differing.some((f) => f.field === 'notes') && !choice.notes && (
                  <Text size="xs" c="dimmed">
                    Notes: unless you pick one side, both notes are kept, one after the other.
                  </Text>
                )}
              </>
            ) : (
              <Text size="sm" c="dimmed">
                No differing values: the kept account&apos;s details stay, empty ones are filled from the duplicate.
              </Text>
            )}
          </>
        )}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button color="red" leftSection={<IconGitMerge size={16} />} disabled={!pv} loading={merge.isPending} onClick={() => merge.mutate(undefined)}>
            Merge into {pv?.keep.name ?? '…'}
          </Button>
        </Group>
      </Stack>
    </Modal>
  )
}

/** Accounts page: groups of accounts that look like the same company. */
export function DuplicatesModal({ opened, onClose }: { opened: boolean; onClose: () => void }) {
  const { data, isFetching } = useQuery({ queryKey: ['account-duplicates', 'all'], queryFn: () => api<DupGroup[]>('/accounts/duplicates'), enabled: opened })
  const [merging, setMerging] = useState<{ keep: number; drop: number } | null>(null)
  const dismiss = useApiMutation((p: { a: number; b: number }) => api(`/accounts/${p.a}/not-duplicate`, { method: 'POST', body: { other_id: p.b } }), {
    invalidate: [['account-duplicates']],
    success: 'Not suggested again',
  })
  return (
    <Modal opened={opened} onClose={onClose} title="Possible duplicate accounts" size="xl">
      <Stack>
        <Text size="sm" c="dimmed">
          Accounts with the same name once accents, punctuation, spaces and legal forms (SA, Ltd, GmbH…) are ignored, with very similar names, or with the same web domain. The first account of each group has the most linked to it.
        </Text>
        {isFetching && !data && <Text c="dimmed">Looking for duplicates…</Text>}
        {data && data.length === 0 && <Alert color="green">No likely duplicates found.</Alert>}
        <ScrollArea.Autosize mah={560}>
          <Stack gap="sm">
            {data?.map((g) => (
              <Card key={g.accounts.map((a) => a.id).join('-')} withBorder p="sm">
                <Group gap={6} mb={6}>
                  {g.reasons.map((r) => (
                    <Badge key={r} size="xs" variant="light">
                      {r}
                    </Badge>
                  ))}
                </Group>
                <Table fz="sm" verticalSpacing={3}>
                  <Table.Tbody>
                    {g.accounts.map((a, i) => (
                      <Table.Tr key={a.id}>
                        <Table.Td>
                          <Text component="a" href={`/accounts/${a.id}`} target="_blank" size="sm" fw={i === 0 ? 700 : 500} c="violet">
                            {a.name}
                          </Text>
                          <Text size="xs" c="dimmed">
                            {[ACCOUNT_TYPES[a.account_type] ?? a.account_type, a.domain, a.country, `created ${fmtDate(a.created_at)}`].filter(Boolean).join(' · ')}
                          </Text>
                        </Table.Td>
                        <Table.Td>
                          <Text size="xs">
                            {a.contacts} contacts · {a.opportunities} deals · {a.licence_lines} licence lines
                          </Text>
                        </Table.Td>
                        <Table.Td ta="right">
                          {i > 0 && (
                            <Group gap={4} justify="flex-end" wrap="nowrap">
                              <Button size="compact-xs" variant="light" leftSection={<IconGitMerge size={12} />} onClick={() => setMerging({ keep: g.accounts[0].id, drop: a.id })}>
                                Merge into first
                              </Button>
                              <Button size="compact-xs" variant="subtle" color="gray" loading={dismiss.isPending} onClick={() => dismiss.mutate({ a: g.accounts[0].id, b: a.id })}>
                                Not a duplicate
                              </Button>
                            </Group>
                          )}
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </Card>
            ))}
          </Stack>
        </ScrollArea.Autosize>
      </Stack>
      {merging && <MergeAccountsModal opened={!!merging} onClose={() => setMerging(null)} accountId={merging.keep} otherId={merging.drop} onMerged={() => setMerging(null)} />}
    </Modal>
  )
}
