permissionset 50121 "SP CONNECTOR POST"
{
    // 1.4 (B6a): lets the Smart Payables backend create (and post) purchase invoices and set
    // the payment hold; 1.5 (B6b) also credit memos. Assign to the backend's Entra app together with SP CONNECTOR READ and
    // BC's own "D365 PURCH DOC, POST" (or, in a sandbox, D365 BUS FULL ACCESS), which cover
    // posting itself including the India GST and TDS tables.
    Assignable = true;
    Caption = 'Smart Payables connector (create and post)';
    IncludedPermissionSets = "SP CONNECTOR READ";

    Permissions =
        tabledata "SP Posting Request" = RIMD,
        table "SP Posting Request" = X,
        table "SP Setup Check Buffer" = X,
        tabledata "SP Setup Check Buffer" = RIMD,
        tabledata "Purchase Header" = RIMD,
        tabledata "Purchase Line" = RIMD,
        tabledata "Item Charge Assignment (Purch)" = RIMD,
        // 1.5.1: BC keeps a copy of every purchase invoice / credit memo for its own APIs and
        // updates it whenever a document is created or changed
        tabledata "Purch. Inv. Entity Aggregate" = RIMD,
        tabledata "Purch. Cr. Memo Entity Buffer" = RIMD,
        tabledata "Item Charge" = R,
        tabledata "Purch. Inv. Header" = R,
        tabledata "Purch. Cr. Memo Hdr." = R,
        tabledata Currency = R,
        tabledata "Currency Exchange Rate" = R,
        tabledata "Purchases & Payables Setup" = R,
        tabledata "Vendor Ledger Entry" = RM,
        codeunit "SP Posting Processor" = X,
        codeunit "SP Field Writer" = X,
        codeunit "SP GST Reader" = X,
        page "SP Posting Request API" = X,
        page "SP Posting Setup Check API" = X;
}
