page 50132 "SP Posting Request API"
{
    // POST .../api/smartpayables/ap/v1.0/companies({id})/postingRequests
    //      {"idempotencyKey": "...", "requestType": "PurchaseInvoice", "payload": "{json}"}
    // then POST .../postingRequests({id})/Microsoft.NAV.process
    // 1.4 (B6a): Smart Payables creates (and optionally posts) purchase invoices and sets the
    // payment hold on posted ones. A failed request keeps BC unchanged and says why.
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
                field(status; Rec.Status) { Editable = false; }
                field(documentNo; Rec."Document No.") { Editable = false; }
                field(postedDocumentNo; Rec."Posted Document No.") { Editable = false; }
                field(gstAmount; Rec."GST Amount") { Editable = false; }
                field(errorText; Rec."Error Text") { Editable = false; }
                field(processedAt; Rec."Processed At") { Editable = false; }
            }
        }
    }

    trigger OnAfterGetRecord()
    begin
        PayloadText := '';  // not sent back: it can be large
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
        PayloadText: Text;
}
