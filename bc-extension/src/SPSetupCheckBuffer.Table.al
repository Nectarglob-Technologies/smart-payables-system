table 50123 "SP Setup Check Buffer"
{
    // 1.4 (B6a): in-memory results of the posting setup check. Never stored.
    Caption = 'SP Setup Check Buffer';
    TableType = Temporary;
    DataClassification = SystemMetadata;

    fields
    {
        field(1; "Entry No."; Integer) { Caption = 'Entry No.'; }
        field(2; "Check Code"; Code[50]) { Caption = 'Check Code'; }
        field(3; Title; Text[250]) { Caption = 'Title'; }
        field(4; OK; Boolean) { Caption = 'OK'; }
        field(5; Detail; Text[2048]) { Caption = 'Detail'; }
        field(6; "Check Id"; Guid) { Caption = 'Check Id'; }
    }

    keys
    {
        key(PK; "Entry No.") { Clustered = true; }
    }
}
