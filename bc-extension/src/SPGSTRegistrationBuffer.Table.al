table 50120 "SP GST Registration Buffer"
{
    // In-memory copy of the India app's "GST Registration Nos." table, filled by the
    // companyGstRegistrations API page (an API page can't use that table directly without a
    // dependency on the India apps). Never stored in the database.
    Caption = 'SP GST Registration Buffer';
    TableType = Temporary;
    DataClassification = SystemMetadata;

    fields
    {
        field(1; "GST Registration No."; Code[20]) { Caption = 'GST Registration No.'; }
        field(2; "State Code"; Code[10]) { Caption = 'State Code'; }
        field(3; "GST State Code"; Code[2]) { Caption = 'GST State Code'; }
        field(4; Description; Text[100]) { Caption = 'Description'; }
        field(5; "Source System Id"; Guid) { Caption = 'Source System Id'; }
        field(6; "Last Modified"; DateTime) { Caption = 'Last Modified'; }
    }

    keys
    {
        key(PK; "GST Registration No.") { Clustered = true; }
    }
}
