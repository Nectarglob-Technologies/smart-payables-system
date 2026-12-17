page 50132 "SP Posting Request API"
{
    // POST .../api/smartpayables/ap/v1.0/companies({id})/postingRequests
    //      {"idempotencyKey": "...", "requestType": "PurchaseInvoice", "payload": "{json}"}
    // then POST .../postingRequests({id})/Microsoft.NAV.process
    // 1.4 (B6a): Smart Payables creates (and optionally posts) purchase invoices and sets the
    // payment hold on posted ones; 1.5 (B6b) also credit memos (requestType "CreditMemo"). A failed request keeps BC unchanged and says why.
    PageType = API;
    APIPublisher = 'smartpayables';
    APIGroup = 'ap';
    APIVersion = 'v1.0';
    EntityName = 'postingRequest';
    EntitySetName = 'postingRequests';
    SourceTable = "SP Posting Request";
    ODataKeyFields = SystemId;
    InsertAllowed = true;
    ModifyAllowed = false;
    DeleteAllowed = false;
    DelayedInsert = true;

    layout
    {
        area(Content)
        {
            repeater(Records)
            {
                field(id; Rec.SystemId) { Editable = false; }
                field(idempotencyKey; Rec."Idempotency Key") { }
                field(requestType; Rec."Request Type") { }
                field(payload; PayloadText)
                {
                    trigger OnValidate()
                    begin
                        Rec.SetPayload(PayloadText);
                    end;
                }
                // 1.5: a document created here and posted later by an accountant shows as Posted
                field(status; StatusValue) { Editable = false; }
                field(documentNo; Rec."Document No.") { Editable = false; }
                field(postedDocumentNo; PostedNo) { Editable = false; }
                field(gstAmount; GstAmount) { Editable = false; }
                field(tdsAmount; TdsAmount) { Editable = false; }
                field(exchangeRate; Rec."Exchange Rate") { Editable = false; }
                field(errorText; Rec."Error Text") { Editable = false; }
                field(processedAt; Rec."Processed At") { Editable = false; }
            }
        }
    }

    trigger OnAfterGetRecord()
    var
        PurchInvHeader: Record "Purch. Inv. Header";
        PurchCrMemoHeader: Record "Purch. Cr. Memo Hdr.";
    begin
        PayloadText := '';  // not sent back: it can be large
        StatusValue := Rec.Status;
        PostedNo := Rec."Posted Document No.";
        GstAmount := Rec."GST Amount";
        TdsAmount := Rec."TDS Amount";
        if (Rec.Status <> Rec.Status::Created) or (Rec."Document No." = '') then
            exit;
        // 1.5 (B6b): created by us, posted since in BC (ERP_POST_MODE=create)?
        case Rec."Request Type" of
            Rec."Request Type"::PurchaseInvoice:
                begin
                    PurchInvHeader.SetRange("Pre-Assigned No.", Rec."Document No.");
                    if PurchInvHeader.FindLast() then
                        PostedNo := PurchInvHeader."No.";
                end;
            Rec."Request Type"::CreditMemo:
                begin
                    PurchCrMemoHeader.SetRange("Pre-Assigned No.", Rec."Document No.");
                    if PurchCrMemoHeader.FindLast() then
                        PostedNo := PurchCrMemoHeader."No.";
                end;
        end;
        if PostedNo <> '' then begin
            StatusValue := StatusValue::Posted;
            GstAmount := GstReader.PostedGst(PostedNo);
            TdsAmount := GstReader.PostedTds(PostedNo);
        end;
    end;

    [ServiceEnabled]
    procedure Process(var ActionContext: WebServiceActionContext)
    var
        Request: Record "SP Posting Request";
    begin
        Request.Get(Rec."Entry No.");
        if Request.Status in [Request.Status::New, Request.Status::Failed] then begin
            Commit();
            ClearLastError();
            if Codeunit.Run(Codeunit::"SP Posting Processor", Request) then
                Request.Get(Request."Entry No.")
            else begin
                Request.Get(Request."Entry No.");
                Request.Status := Request.Status::Failed;
                Request."Error Text" := CopyStr(GetLastErrorText(), 1, MaxStrLen(Request."Error Text"));
            end;
            Request."Processed At" := CurrentDateTime();
            Request.Modify();
            Commit();
        end;
        ActionContext.SetObjectType(ObjectType::Page);
        ActionContext.SetObjectId(Page::"SP Posting Request API");
        ActionContext.AddEntityKey(Rec.FieldNo(SystemId), Request.SystemId);
        ActionContext.SetResultCode(WebServiceActionResultCode::Get);
    end;

    var
        GstReader: Codeunit "SP GST Reader";
        PayloadText: Text;
        PostedNo: Code[20];
        GstAmount: Decimal;
        TdsAmount: Decimal;
        StatusValue: Option New,Created,Posted,Done,Failed;
}
