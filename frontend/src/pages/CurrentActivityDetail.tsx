import { Alert, Anchor, Button, Card, Grid, Group, Menu, Modal, Select, SimpleGrid, Stack, Text, TextInput, Title } from '@mantine/core'
import { DateInput } from '@mantine/dates'
import { modals } from '@mantine/modals'
import { IconChevronDown, IconEdit, IconTargetArrow, IconTrash } from '@tabler/icons-react'
import { useQuery } from '@tanstack/react-query'
import dayjs from 'dayjs'
import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api } from '../api'
import { useAuth } from '../auth'
import { Activities } from '../components/Activities'
import { AccountPicker, Field, PageHeader } from '../components/common'
import { useApiMutation, useBrands } from '../hooks'
import { fmtDate, INQUIRY_CHANNELS, INQUIRY_KINDS, INQUIRY_STATUSES } from '../labels'
import type { Inquiry } from '../types'
import { INQUIRY_KEYS, InquiryFormModal, PriorityBadge, StatusBadge } from './CurrentActivities'

function ConvertModal({ inquiry, opened, onClose }: { inquiry: Inquiry; opened: boolean; onClose: () => void }) {
  const nav = useNavigate()
  const { data: brands } = useBrands()
  const [title, setTitle] = useState(inquiry.title)
  const [accountId, setAccountId] = useState<number | null>(inquiry.account_id)
  const [brandId, setBrandId] = useState<number | null>(inquiry.brand_id)
  const [close, setClose] = useState<Date | null>(null)
  useEffect(() => {
    if (opened) {
      setTitle(inquiry.title)
      setAccountId(inquiry.account_id)
      setBrandId(inquiry.brand_id)
    }
  }, [opened, inquiry])
  const convert = useApiMutation(
    () =>
      api<{ opportunity_id: number }>(`/inquiries/${inquiry.id}/convert`, {
        method: 'POST',
        body: { title, account_id: accountId, brand_id: brandId, expected_close_date: close ? dayjs(close).format('YYYY-MM-DD') : null },
      }),
    {
      invalidate: [...INQUIRY_KEYS, ['opportunities'], ['board'], ['dashboard']],
      success: 'Opportunity created',
      onSuccess: (r) => nav(`/opportunities/${r.opportunity_id}`),
    },
  )
  return (
    <Modal opened={opened} onClose={onClose} title="Convert to an opportunity">
      <Stack>
        <Text size="sm" c="dimmed">
          Creates an opportunity in the first stage of New Business, with this current activity's contact, owner and platform. The current activity is marked
          “Converted to deal” and links to it. Add products and value on the opportunity.
        </Text>
        <TextInput label="Opportunity title" value={title} onChange={(e) => setTitle(e.target.value)} required />
        <AccountPicker label="Account" required value={accountId} initialLabel={inquiry.account?.name} onChange={setAccountId} allowCreate />
        <Select
          label="Brand"
          required
          data={(brands ?? []).map((b) => ({ value: String(b.id), label: b.name }))}
          value={brandId ? String(brandId) : null}
          onChange={(x) => setBrandId(x ? Number(x) : null)}
        />
        <DateInput label="Expected close" value={close} onChange={(d) => setClose(d ? dayjs(d).toDate() : null)} valueFormat="DD MMM YYYY" clearable />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancel
          </Button>
          <Button leftSection={<IconTargetArrow size={16} />} disabled={!title.trim() || !accountId || !brandId} loading={convert.isPending} onClick={() => convert.mutate(undefined)}>
            Create opportunity
          </Button>
        </Group>
      </Stack>
    </Modal>
  )
}

export default function CurrentActivityDetail() {
  const id = Number(useParams().id)
  const nav = useNavigate()
  const { canWrite } = useAuth()
  const [editing, setEditing] = useState(false)
  const [converting, setConverting] = useState(false)
  const { data: i } = useQuery({ queryKey: ['inquiry', id], queryFn: () => api<Inquiry>(`/inquiries/${id}`) })
  const setStatus = useApiMutation((status: string) => api(`/inquiries/${id}`, { method: 'PATCH', body: { status } }), {
    invalidate: INQUIRY_KEYS,
    success: 'Status updated',
  })
  const remove = useApiMutation(() => api(`/inquiries/${id}`, { method: 'DELETE' }), {
    invalidate: INQUIRY_KEYS,
    success: 'Deleted',
    onSuccess: () => nav('/current-activities'),
  })
  if (!i) return null
  const converted = i.status === 'converted'

  return (
    <>
      <PageHeader
        help="current-activities"
        title={
          <Group gap="sm">
            {i.title}
            <StatusBadge status={i.status} />
            <PriorityBadge priority={i.priority} />
          </Group>
        }
        subtitle={[INQUIRY_KINDS[i.kind] ?? i.kind, i.account?.name, i.brand?.name].filter(Boolean).join(' · ')}
        actions={
          canWrite && (
            <>
              {!converted && (
                <Menu position="bottom-end">
                  <Menu.Target>
                    <Button variant="default" rightSection={<IconChevronDown size={14} />}>
                      Set status
                    </Button>
                  </Menu.Target>
                  <Menu.Dropdown>
                    {Object.entries(INQUIRY_STATUSES)
                      .filter(([k]) => k !== 'converted' && k !== i.status)
                      .map(([k, label]) => (
                        <Menu.Item key={k} onClick={() => setStatus.mutate(k)}>
                          {label}
                        </Menu.Item>
                      ))}
                  </Menu.Dropdown>
                </Menu>
              )}
              {!converted && (
                <Button leftSection={<IconTargetArrow size={16} />} onClick={() => setConverting(true)}>
                  Convert to opportunity
                </Button>
              )}
              <Button variant="default" leftSection={<IconEdit size={16} />} onClick={() => setEditing(true)}>
                Edit
              </Button>
              <Button
                variant="subtle"
                color="red"
                aria-label="Delete"
                onClick={() =>
                  modals.openConfirmModal({
                    title: 'Delete this current activity?',
                    children: <Text size="sm">Its timeline is deleted with it. An opportunity it was converted into is kept.</Text>,
                    labels: { confirm: 'Delete', cancel: 'Cancel' },
                    confirmProps: { color: 'red' },
                    onConfirm: () => remove.mutate(undefined),
                  })
                }
              >
                <IconTrash size={16} />
              </Button>
            </>
          )
        }
      />
      {i.opportunity_id && (
        <Alert color="teal" variant="light" mb="md" icon={<IconTargetArrow size={18} />}>
          Converted into an opportunity:{' '}
          <Anchor component={Link} to={`/opportunities/${i.opportunity_id}`} fw={600}>
            open the deal
          </Anchor>
          {i.closed_at && ` (${fmtDate(i.closed_at)})`}
        </Alert>
      )}
      {i.overdue && (
        <Alert color="red" variant="light" mb="md">
          The answer-by date ({fmtDate(i.due_on)}) has passed.
        </Alert>
      )}
      <Grid>
        <Grid.Col span={{ base: 12, md: 5 }}>
          <Stack>
            <Card withBorder>
              <SimpleGrid cols={2} spacing="sm">
                <Field label="Account">
                  {i.account && (
                    <Anchor component={Link} to={`/accounts/${i.account.id}`} size="sm">
                      {i.account.name}
                    </Anchor>
                  )}
                </Field>
                <Field label="Contact">
                  {i.contact && (
                    <Anchor component={Link} to={`/contacts/${i.contact.id}`} size="sm">
                      {i.contact.full_name}
                    </Anchor>
                  )}
                </Field>
                <Field label="Brand">{i.brand?.name}</Field>
                <Field label="Via platform">{i.referring_platform?.name}</Field>
                <Field label="Came in by">{i.channel ? INQUIRY_CHANNELS[i.channel] : null}</Field>
                <Field label="Owner">{i.owner?.full_name}</Field>
                <Field label="Received">{fmtDate(i.received_on)}</Field>
                <Field label="Answer by">{i.due_on ? fmtDate(i.due_on) : null}</Field>
                {i.closed_at && <Field label="Closed">{fmtDate(i.closed_at)}</Field>}
              </SimpleGrid>
            </Card>
            <Card withBorder>
              <Title order={6} mb={4}>
                Details
              </Title>
              <Text size="sm" style={{ whiteSpace: 'pre-wrap' }} c={i.description ? undefined : 'dimmed'}>
                {i.description || 'No details yet.'}
              </Text>
              <Title order={6} mt="md" mb={4}>
                Answer / outcome
              </Title>
              <Text size="sm" style={{ whiteSpace: 'pre-wrap' }} c={i.outcome ? undefined : 'dimmed'}>
                {i.outcome || 'Not answered yet.'}
              </Text>
            </Card>
          </Stack>
        </Grid.Col>
        <Grid.Col span={{ base: 12, md: 7 }}>
          <Card withBorder>
            <Title order={5} mb="xs">
              Timeline
            </Title>
            <Activities link={{ inquiry_id: id }} />
          </Card>
        </Grid.Col>
      </Grid>
      <InquiryFormModal opened={editing} onClose={() => setEditing(false)} inquiry={i} />
      <ConvertModal inquiry={i} opened={converting} onClose={() => setConverting(false)} />
    </>
  )
}
