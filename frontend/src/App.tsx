import { useState } from "react";
import { Tab, TabList, Title1 } from "@fluentui/react-components";
import HealthPanel from "./HealthPanel";
import BcSyncPanel from "./BcSyncPanel";
import VendorsPanel from "./VendorsPanel";
import OrdersPanel from "./OrdersPanel";

type TabId = "health" | "sync" | "vendors" | "orders";

export default function App() {
  const [tab, setTab] = useState<TabId>("health");

  return (
    <main style={{ padding: 48, display: "flex", flexDirection: "column", gap: 24 }}>
      <Title1>Smart Payables</Title1>
      <TabList selectedValue={tab} onTabSelect={(_, data) => setTab(data.value as TabId)}>
        <Tab value="health">Health</Tab>
        <Tab value="sync">BC sync</Tab>
        <Tab value="vendors">Vendors</Tab>
        <Tab value="orders">Purchase orders</Tab>
      </TabList>
      {tab === "health" && <HealthPanel />}
      {tab === "sync" && <BcSyncPanel />}
      {tab === "vendors" && <VendorsPanel />}
      {tab === "orders" && <OrdersPanel />}
    </main>
  );
}
