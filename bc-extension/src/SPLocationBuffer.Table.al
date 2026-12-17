table 50121 "SP Location Buffer"
{
    // In-memory copy of BC locations with the India GST fields (State Code, GST Registration
    // No.), filled by the locations API page. Read through RecordRef so this extension needs
    // no dependency on the India apps. Never stored in the database.
    Caption = 'SP Location Buffer';
    TableType = Temporary;
    DataClassification = SystemMetadata;

    fields
    {
        field(1; "Code"; Code[10]) { Caption = 'Code'; }
        field(2; Name; Text[100]) { Caption = 'Name'; }
        field(3; "State Code"; Code[10]) { Caption = 'State Code'; }
        field(4; "GST Registration No."; Code[20]) { Caption = 'GST Registration No.'; }
        field(5; "Source System Id"; Guid) { Caption = 'Source System Id'; }
        field(6; "Last Modified"; DateTime) { Caption = 'Last Modified'; }
    }

    keys
    {
        key(PK; "Code") { Clustered = true; }
    }
}
