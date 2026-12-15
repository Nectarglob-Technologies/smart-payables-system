codeunit 50121 "SP Ledger Reader"
{
    // B0: what is still owed on a posted purchase invoice, from its vendor ledger entry.
    // Vendor ledger amounts are negative for invoices: returned as positive numbers here.

    procedure Read(var Entry: Record "Vendor Ledger Entry"; var Amount: Decimal; var Remaining: Decimal; var LastPaymentDate: Date)
    var
        Detail: Record "Detailed Vendor Ledg. Entry";
    begin
        Entry.CalcFields(Amount, "Remaining Amount");
        Amount := -Entry.Amount;
        Remaining := -Entry."Remaining Amount";
        LastPaymentDate := 0D;
        if not Entry.Open then
            LastPaymentDate := Entry."Closed at Date";
        Detail.SetRange("Vendor Ledger Entry No.", Entry."Entry No.");
        Detail.SetRange("Entry Type", Detail."Entry Type"::Application);
        Detail.SetRange(Unapplied, false);
        if Detail.FindLast() then
            if Detail."Posting Date" > LastPaymentDate then
                LastPaymentDate := Detail."Posting Date";
    end;
}
