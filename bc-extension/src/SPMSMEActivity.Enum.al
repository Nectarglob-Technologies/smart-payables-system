enum 50121 "SP MSME Activity"
{
    // Traders are not covered by the MSME payment rule (section 43B(h)).
    Extensible = false;

    value(0; " ") { Caption = ' '; }
    value(1; Manufacturing) { Caption = 'Manufacturing'; }
    value(2; Services) { Caption = 'Services'; }
    value(3; Trading) { Caption = 'Trading'; }
}
