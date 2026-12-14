import { useEffect, useState } from "react";
import { Caption1, Dropdown, Option } from "@fluentui/react-components";
import { ApiError, getJson, Me, setUserEmail } from "./api";

interface User {
  email: string;
  display_name: string;
  roles: string[];
}

// Local development only: pick which demo user you are. Stage B replaces this with Microsoft sign-in.
export default function UserSwitcher({ me, onChange }: { me: Me | null; onChange: () => void }) {
  const [users, setUsers] = useState<User[]>([]);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getJson<User[]>("/api/v1/users")
      .then(setUsers)
      .catch((e: ApiError) => setError(e.message));
  }, []);

  if (error) return <Caption1>Users: {error}</Caption1>;

  return (
    <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
      <Caption1>Signed in as</Caption1>
      <Dropdown
        style={{ minWidth: 260 }}
        value={me ? me.display_name : ""}
        selectedOptions={me ? [me.email] : []}
        onOptionSelect={(_, data) => {
          if (data.optionValue) {
            setUserEmail(data.optionValue);
            onChange();
          }
        }}
      >
        {users.map((u) => (
          <Option key={u.email} value={u.email} text={u.display_name}>
            {u.display_name} — {u.roles.join(", ")}
          </Option>
        ))}
      </Dropdown>
    </div>
  );
}
