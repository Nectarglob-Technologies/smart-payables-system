codeunit 50124 "SP GST Reader"
{
    // 1.4 (B6a): the GST BC calculated on a posted purchase invoice: the sum of its Detailed GST
    // Ledger Entries (India app; read by name, so no dependency). 0 without the India apps.

    procedure PostedGst(DocumentNo: Code[20]): Decimal
    begin
        exit(SumByDocument('Detailed GST Ledger Entry', 'GST Amount', DocumentNo));
    end;

    // 1.5 (B6b): the TDS BC deducted on a posted invoice (India TDS app's TDS Entry)
    procedure PostedTds(DocumentNo: Code[20]): Decimal
    begin
        exit(SumByDocument('TDS Entry', 'TDS Amount', DocumentNo));
    end;

    local procedure SumByDocument(TableName: Text; AmountName: Text; DocumentNo: Code[20]): Decimal
    var
        RecRef: RecordRef;
        TableNo: Integer;
        DocField: Integer;
        AmountField: Integer;
        Amount: Decimal;
        Total: Decimal;
    begin
        TableNo := FieldReader.FindTableNo(TableName);
        if TableNo = 0 then
            exit(0);
        RecRef.Open(TableNo);
        DocField := FieldReader.FindFieldNo(RecRef, 'Document No.');
        AmountField := FieldReader.FindFieldNo(RecRef, AmountName);
        if (DocField = 0) or (AmountField = 0) then begin
            RecRef.Close();
            exit(0);
        end;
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
