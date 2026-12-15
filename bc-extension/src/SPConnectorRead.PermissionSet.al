permissionset 50120 "SP CONNECTOR READ"
{
    // Assign to the Smart Payables backend's Entra app (page "Microsoft Entra Applications"),
    // together with D365 READ (which covers the India app's "GST Registration Nos." table,
    // not referenced here so this extension needs no India dependency). Read only.
    Assignable = true;
    Caption = 'Smart Payables connector (read)';

    Permissions =
        tabledata Vendor = R,
        tabledata "Vendor Bank Account" = R,
        tabledata Item = R,
        tabledata "Purchase Header" = R,
        tabledata "Purchase Line" = R,
        tabledata "Purch. Rcpt. Header" = R,
        tabledata "Purch. Rcpt. Line" = R,
        tabledata "Vendor Ledger Entry" = R,
        tabledata "Detailed Vendor Ledg. Entry" = R,
        tabledata "Payment Terms" = R,
        tabledata AllObjWithCaption = R,
        table "SP GST Registration Buffer" = X,
        tabledata "SP GST Registration Buffer" = RIMD,
        codeunit "SP Field Reader" = X,
        codeunit "SP Ledger Reader" = X,
        page "SP Company GST Reg. API" = X,
        page "SP Vendor API" = X,
        page "SP Vendor Bank Account API" = X,
        page "SP Item API" = X,
        page "SP Purchase Order API" = X,
        page "SP Purchase Order Line API" = X,
        page "SP Purchase Receipt API" = X,
        page "SP Purchase Receipt Line API" = X,
        page "SP Posted Purch. Invoice API" = X,
        page "SP Open Purch. Invoice API" = X;
}
