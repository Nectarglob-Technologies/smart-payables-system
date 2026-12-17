table 50122 "SP Posting Request"
{
    // 1.4 (B6a): a document Smart Payables asks BC to create (and post): a purchase invoice,
    // a payment hold, and from 1.5 (B6b) a credit memo. Kept, so the same
    // request (Idempotency Key) is never done twice, and errors can be read back.
    Caption = 'SP Posting Request';
    DataClassification = CustomerContent;

    fields
    {
        field(1; "Entry No."; Integer) { Caption = 'Entry No.'; AutoIncrement = true; }
        field(2; "Idempotency Key"; Text[100]) { Caption = 'Idempotency Key'; }
        field(3; "Request Type"; Option)
        {
            Caption = 'Request Type';
            OptionMembers = PurchaseInvoice,PaymentHold,CreditMemo;
            OptionCaption = 'Purchase Invoice,Payment Hold,Credit Memo';  // 1.5: CreditMemo
        }
        field(4; Payload; Blob) { Caption = 'Payload'; }
        field(5; Status; Option)
        {
            Caption = 'Status';
            OptionMembers = New,Created,Posted,Done,Failed;
            OptionCaption = 'New,Created,Posted,Done,Failed';
        }
        field(6; "Document No."; Code[20]) { Caption = 'Document No.'; }
        field(7; "Posted Document No."; Code[20]) { Caption = 'Posted Document No.'; }
        field(8; "Error Text"; Text[2048]) { Caption = 'Error Text'; }
        field(9; "GST Amount"; Decimal) { Caption = 'GST Amount'; }
        field(10; "Processed At"; DateTime) { Caption = 'Processed At'; }
        // 1.5 (B6b): BC's rate (INR per unit of the invoice currency) and the TDS it deducted
        field(11; "Exchange Rate"; Decimal) { Caption = 'Exchange Rate'; DecimalPlaces = 0 : 6; }
        field(12; "TDS Amount"; Decimal) { Caption = 'TDS Amount'; }
    }

    keys
    {
        key(PK; "Entry No.") { Clustered = true; }
        key(Idempotency; "Idempotency Key") { Unique = true; }
    }

    procedure SetPayload(Value: Text)
    var
        OutStr: OutStream;
    begin
        Clear(Payload);
        Payload.CreateOutStream(OutStr, TextEncoding::UTF8);
        OutStr.WriteText(Value);
    end;

    procedure GetPayload(): Text
    var
        InStr: InStream;
        Value: Text;
    begin
        CalcFields(Payload);
        if not Payload.HasValue() then
            exit('');
        Payload.CreateInStream(InStr, TextEncoding::UTF8);
        InStr.ReadText(Value);
        exit(Value);
    end;
}
