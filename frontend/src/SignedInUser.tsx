// With Microsoft sign-in (AUTH_MODE=entra): who is signed in, their roles, and Sign out.
import { Button, Caption1, Text } from "@fluentui/react-components";
import type { Me } from "./api";
import { signedInName, signOut } from "./auth";

const ROLE_NAMES: Record<string, string> = {
  admin: "Administrator",
  ap_clerk: "AP clerk",
  ap_manager: "AP manager",
  vendor_master: "Vendor master",
  purchase: "Purchase",
  stores: "Stores",
  tax: "Tax",
  approver: "Approver",
  finance_head: "Finance head",
  viewer: "Viewer",
};

export default function SignedInUser({ me }: { me: Me | null }) {
  return (
    <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
      <div style={{ display: "flex", flexDirection: "column", alignItems: "flex-end" }}>
        <Text weight="semibold">{me?.display_name ?? signedInName()}</Text>
        <Caption1>{me ? me.roles.map((r) => ROLE_NAMES[r] ?? r).join(", ") : ""}</Caption1>
      </div>
      <Button onClick={signOut}>Sign out</Button>
    </div>
  );
}
