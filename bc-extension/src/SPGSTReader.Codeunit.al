codeunit 50124 "SP GST Reader"
{
    // 1.4 (B6a): the GST BC calculated on a posted purchase invoice: the sum of its Detailed GST
    // Ledger Entries (India app; read by name, so no dependency). 0 without the India apps.

    procedure PostedGst(DocumentNo: Code[20]): Decimal
    var
        RecRef: RecordRef;
        TableNo: Integer;
        DocField: Integer;
        AmountField: Integer;
        Amount: Decimal;
        Total: Decimal;
    begin
        TableNo := FieldReader.FindTableNo('Detailed GST Ledger Entry');
        if TableNo = 0 then
            exit(0);
        RecRef.Open(TableNo);
        DocField := FieldReader.FindFieldNo(RecRef, 'Document No.');
        AmountField := FieldReader.FindFieldNo(RecRef, 'GST Amount');
        if (DocField = 0) or (AmountField = 0) then
            exit(0);
        RecRef.Field(DocField).SetRange(DocumentNo);
        if RecRef.FindSet() then
            repeat
                Amount := RecRef.Field(AmountField).Value();
                Total += Abs(Amount);
            until RecRef.Next() = 0;
        RecRef.Close();
        exit(Total);
    end;

    var
        FieldReader: Codeunit "SP Field Reader";
}
