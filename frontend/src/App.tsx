import { useCallback, useEffect, useState } from "react";
import { Caption1, Tab, TabList, Title1 } from "@fluentui/react-components";
import { ApiError, getJson, hasRole, Me } from "./api";
import HealthPanel from "./HealthPanel";
import InvoicesPanel from "./InvoicesPanel";
import ExceptionsPanel from "./ExceptionsPanel";
import ApprovalsPanel from "./ApprovalsPanel";
import DebitNotesPanel from "./DebitNotesPanel";
import BcSyncPanel from "./BcSyncPanel";
import VendorsPanel from "./VendorsPanel";
import OrdersPanel from "./OrdersPanel";
import EmailPanel from "./EmailPanel";
import NotificationsPanel from "./NotificationsPanel";
import JobsPanel from "./JobsPanel";
import ActivityPanel from "./ActivityPanel";
import RulesPanel from "./RulesPanel";
import ItcPanel from "./ItcPanel";
import MsmePanel from "./MsmePanel";
import AttentionBadge from "./AttentionBadge";
import UserSwitcher from "./UserSwitcher";
import SignedInUser from "./SignedInUser";
import { authMode, signOut } from "./auth";
import { forgetDeepLink, takeDeepLink } from "./deepLink";

type TabId = "invoices" | "email" | "notifications" | "exceptions" | "approvals" | "debitnotes" | "itc" | "msme" | "health" | "sync" | "vendors" | "orders" | "jobs" | "activity" | "rules";

export default function App() {
  const [tab, setTab] = useState<TabId>(() => (takeDeepLink("tab") as TabId | null) ?? "invoices");
  const [me, setMe] = useState<Me | null>(null);
  const [meError, setMeError] = useState<string | null>(null);
  const [version, setVersion] = useState(0); // bumps when the user changes: panels reload

  const loadMe = useCallback(() => {
    getJson<Me>("/api/v1/me")
      .then((m) => {
        setMe(m);
        setMeError(null);
      })
      .catch((e: ApiError) => {
        setMe(null);
        setMeError(e.message);
      });
  }, []);

  useEffect(loadMe, [loadMe, version]);

  const canSeeActivity = hasRole(me, "ap_manager", "finance_head");
  const canSeeNotifications = hasRole(me, "admin", "ap_manager", "ap_clerk", "finance_head");

  return (
    <main style={{ padding: 48, display: "flex", flexDirection: "column", gap: 24 }}>
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <Title1>Smart Payables</Title1>
        <div style={{ display: "flex", gap: 12, alignItems: "center" }}>
          <AttentionBadge key={version} onOpen={setTab} />
          {authMode === "entra" ? (
            <SignedInUser me={me} />
          ) : (
            <UserSwitcher me={me} onChange={() => setVersion((v) => v + 1)} />
          )}
        </div>
      </div>
      {meError && (
        <Caption1>
          Sign-in: {meError}
          {authMode === "entra" && " "}
          {authMode === "entra" && <a href="#" onClick={(e) => { e.preventDefault(); signOut(); }}>Sign in as someone else</a>}
        </Caption1>
      )}
      <TabList
        selectedValue={tab}
        onTabSelect={(_, data) => {
          forgetDeepLink("tab");
          forgetDeepLink("invoice");
          setTab(data.value as TabId);
        }}
      >
        <Tab value="invoices">Invoices</Tab>
        <Tab value="email">Email intake</Tab>
        {canSeeNotifications && <Tab value="notifications">Notifications</Tab>}
        <Tab value="exceptions">Exceptions</Tab>
        <Tab value="approvals">Approvals</Tab>
        <Tab value="debitnotes">Debit notes</Tab>
        <Tab value="itc">ITC (GSTR-2B)</Tab>
        <Tab value="msme">MSME</Tab>
        <Tab value="health">Health</Tab>
        <Tab value="sync">BC sync</Tab>
        <Tab value="vendors">Vendors</Tab>
        <Tab value="orders">Purchase orders</Tab>
        <Tab value="jobs">Jobs</Tab>
        {canSeeActivity && <Tab value="activity">Activity</Tab>}
        <Tab value="rules">Rules</Tab>
      </TabList>
      <div key={version}>
        {tab === "invoices" && <InvoicesPanel me={me} />}
        {tab === "email" && <EmailPanel me={me} />}
        {tab === "notifications" && canSeeNotifications && <NotificationsPanel me={me} />}
        {tab === "exceptions" && <ExceptionsPanel me={me} />}
        {tab === "approvals" && <ApprovalsPanel me={me} />}
        {tab === "debitnotes" && <DebitNotesPanel me={me} />}
        {tab === "itc" && <ItcPanel me={me} />}
        {tab === "msme" && <MsmePanel />}
        {tab === "health" && <HealthPanel />}
        {tab === "sync" && <BcSyncPanel />}
        {tab === "vendors" && <VendorsPanel me={me} />}
        {tab === "orders" && <OrdersPanel />}
        {tab === "jobs" && <JobsPanel me={me} />}
        {tab === "activity" && canSeeActivity && <ActivityPanel />}
        {tab === "rules" && <RulesPanel />}
      </div>
    </main>
  );
}
