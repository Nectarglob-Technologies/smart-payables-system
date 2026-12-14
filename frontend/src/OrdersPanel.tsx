import { useEffect, useState } from "react";
import {
  Badge,
  Body1,
  Caption1,
  Card,
  MessageBar,
  MessageBarBody,
  Table,
  TableBody,
  TableCell,
  TableHeader,
  TableHeaderCell,
  TableRow,
} from "@fluentui/react-components";
import { ApiError, formatNumber, getJson } from "./api";

interface OrderLine {
  line_no: number;
  description: string;
  uom: string | null;
  qty_ordered: string;
  qty_received: string;
  qty_invoiced: string;
  qty_claimed: string;
  unit_cost: string;
  hsn_sac_code: string | null;
}

interface Order {
  po_no: string;
  order_date: string;
  status: string;
  vendor_no: string;
  vendor_name: string;
  amount_excl_tax: string | null;
  lines: OrderLine[];
  receipts: { receipt_no: string; receipt_date: string; vendor_shipment_no: string | null }[];
}

export default function OrdersPanel() {
  const [orders, setOrders] = useState<Order[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getJson<Order[]>("/api/v1/purchase-orders")
      .then(setOrders)
      .catch((e: ApiError) => setError(e.message));
  }, []);

  if (error) {
    return (
      <MessageBar intent="error">
        <MessageBarBody>{error}</MessageBarBody>
      </MessageBar>
    );
  }
  if (orders.length === 0) return <p>No purchase orders yet: run a sync on the BC sync tab.</p>;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 20 }}>
      {orders.map((order) => (
        <Card key={order.po_no}>
          <Body1>
            <b>{order.po_no}</b> · {order.vendor_name} ({order.vendor_no}) · {order.order_date}{" "}
            <Badge color={order.status === "closed" ? "informative" : "success"}>{order.status}</Badge>
          </Body1>
          <Caption1>
            Receipts:{" "}
            {order.receipts.length === 0
              ? "none"
              : order.receipts
                  .map((r) => `${r.receipt_no} (${r.receipt_date}${r.vendor_shipment_no ? `, ${r.vendor_shipment_no}` : ""})`)
                  .join(", ")}
          </Caption1>
          <Table size="small" aria-label={`Lines of ${order.po_no}`}>
            <TableHeader>
              <TableRow>
                <TableHeaderCell>Line</TableHeaderCell>
                <TableHeaderCell>Description</TableHeaderCell>
                <TableHeaderCell>HSN/SAC</TableHeaderCell>
                <TableHeaderCell>Ordered</TableHeaderCell>
                <TableHeaderCell>Received</TableHeaderCell>
                <TableHeaderCell>Invoiced</TableHeaderCell>
                <TableHeaderCell title="By our invoices not yet posted to BC">Claimed by invoices</TableHeaderCell>
                <TableHeaderCell>Unit cost (₹)</TableHeaderCell>
              </TableRow>
            </TableHeader>
            <TableBody>
              {order.lines.map((line) => (
                <TableRow key={line.line_no}>
                  <TableCell>{line.line_no}</TableCell>
                  <TableCell>{line.description}</TableCell>
                  <TableCell>{line.hsn_sac_code ?? "—"}</TableCell>
                  <TableCell>
                    {formatNumber(line.qty_ordered)} {line.uom ?? ""}
                  </TableCell>
                  <TableCell>{formatNumber(line.qty_received)}</TableCell>
                  <TableCell>{formatNumber(line.qty_invoiced)}</TableCell>
                  <TableCell>{formatNumber(line.qty_claimed)}</TableCell>
                  <TableCell>{formatNumber(line.unit_cost)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Card>
      ))}
    </div>
  );
}
