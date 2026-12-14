page 50123 "SP Item API"
{
    // GET .../api/smartpayables/ap/v1.0/companies({id})/items
    PageType = API;
    APIPublisher = 'smartpayables';
    APIGroup = 'ap';
    APIVersion = 'v1.0';
    EntityName = 'item';
    EntitySetName = 'items';
    SourceTable = Item;
    ODataKeyFields = SystemId;
    Editable = false;
    InsertAllowed = false;
    ModifyAllowed = false;
    DeleteAllowed = false;

    layout
    {
        area(Content)
        {
            repeater(Records)
            {
                field(id; Rec.SystemId) { }
                field(number; Rec."No.") { }
                field(displayName; Rec.Description) { }
                field(type; ItemTypeText) { }
                field(baseUnitOfMeasure; Rec."Base Unit of Measure") { }
                field(hsnSacCode; HsnSacCode) { }
                field(gstGroupCode; GstGroupCode) { }
                field(blocked; Rec.Blocked) { }
                field(lastModifiedDateTime; Rec.SystemModifiedAt) { }
            }
        }
    }

    trigger OnAfterGetRecord()
    var
        RecRef: RecordRef;
    begin
        RecRef.GetTable(Rec);
        HsnSacCode := FieldReader.GetText(RecRef, 'HSN/SAC Code');
        GstGroupCode := FieldReader.GetText(RecRef, 'GST Group Code');
        ItemTypeText := Format(Rec.Type);
    end;

    var
        FieldReader: Codeunit "SP Field Reader";
        HsnSacCode: Text;
        GstGroupCode: Text;
        ItemTypeText: Text;
}
