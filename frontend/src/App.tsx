import { Center, Loader } from '@mantine/core'
import type { ReactNode } from 'react'
import { Navigate, Route, Routes, useLocation } from 'react-router-dom'
import { useAuth } from './auth'
import Layout from './components/Layout'
import AccountDetail from './pages/AccountDetail'
import Accounts from './pages/Accounts'
import ContactDetail from './pages/ContactDetail'
import Contacts from './pages/Contacts'
import CurrentActivities from './pages/CurrentActivities'
import CurrentActivityDetail from './pages/CurrentActivityDetail'
import Campaigns, { CampaignDetail } from './pages/Campaigns'
import Dashboard from './pages/Dashboard'
import Help from './pages/Help'
import EmailTemplates, { EmailTemplateEdit } from './pages/EmailTemplates'
import ImportPage from './pages/Import'
import Insights from './pages/Insights'
import ReportEdit from './pages/ReportEdit'
import Reports from './pages/Reports'
import Login, { SsoCallback } from './pages/Login'
import MarketingOverview, { AudienceDetail, Audiences } from './pages/Marketing'
import MailingLists, { MailingListDetail } from './pages/MailingLists'
import OpportunityDetail from './pages/OpportunityDetail'
import OpportunityEdit from './pages/OpportunityEdit'
import Opportunities from './pages/Opportunities'
import PipelineBoard from './pages/PipelineBoard'
import Products from './pages/Products'
import QuoteTemplates from './pages/QuoteTemplates'
import SystemStatus from './pages/SystemStatus'
import Users from './pages/Users'
import WebForms, { WebFormDetail } from './pages/WebForms'
import WebsiteTracking from './pages/WebsiteTracking'

function Protected({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth()
  const loc = useLocation()
  if (loading)
    return (
      <Center h="100vh">
        <Loader />
      </Center>
    )
  if (!user) return <Navigate to="/login" state={{ from: loc.pathname }} replace />
  return <>{children}</>
}

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route path="/sso" element={<SsoCallback />} />
      <Route
        element={
          <Protected>
            <Layout />
          </Protected>
        }
      >
        <Route path="/" element={<Dashboard />} />
        <Route path="/pipeline" element={<PipelineBoard />} />
        <Route path="/insights" element={<Insights />} />
        <Route path="/reports" element={<Reports />} />
        <Route path="/reports/:id" element={<ReportEdit />} />
        <Route path="/opportunities" element={<Opportunities />} />
        <Route path="/opportunities/new" element={<OpportunityEdit />} />
        <Route path="/opportunities/:id" element={<OpportunityDetail />} />
        <Route path="/opportunities/:id/edit" element={<OpportunityEdit />} />
        <Route path="/current-activities" element={<CurrentActivities />} />
        <Route path="/current-activities/:id" element={<CurrentActivityDetail />} />
        <Route path="/accounts" element={<Accounts />} />
        <Route path="/accounts/:id" element={<AccountDetail />} />
        <Route path="/contacts" element={<Contacts />} />
        <Route path="/contacts/:id" element={<ContactDetail />} />
        <Route path="/products" element={<Products />} />
        <Route path="/quote-templates" element={<QuoteTemplates />} />
        <Route path="/marketing" element={<MarketingOverview />} />
        <Route path="/marketing/audiences" element={<Audiences />} />
        <Route path="/marketing/audiences/:id" element={<AudienceDetail />} />
        <Route path="/email/campaigns" element={<Campaigns />} />
        <Route path="/email/campaigns/:id" element={<CampaignDetail />} />
        <Route path="/email/templates" element={<EmailTemplates />} />
        <Route path="/email/templates/:id" element={<EmailTemplateEdit />} />
        <Route path="/email/lists" element={<MailingLists />} />
        <Route path="/email/lists/:id" element={<MailingListDetail />} />
        <Route path="/import" element={<ImportPage />} />
        <Route path="/users" element={<Users />} />
        <Route path="/system" element={<SystemStatus />} />
        <Route path="/web-forms" element={<WebForms />} />
        <Route path="/tracking" element={<WebsiteTracking />} />
        <Route path="/help" element={<Help />} />
        <Route path="/help/:topic" element={<Help />} />
        <Route path="/web-forms/:id" element={<WebFormDetail />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  )
}
