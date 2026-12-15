enum 50120 "SP MSME Category"
{
    // Udyam classification of a vendor (MSMED Act). Micro and small vendors registered on
    // Udyam must be paid within 45 days (written agreement) or 15 days (section 43B(h)).
    Extensible = false;

    value(0; None) { Caption = 'None'; }
    value(1; Micro) { Caption = 'Micro'; }
    value(2; Small) { Caption = 'Small'; }
    value(3; Medium) { Caption = 'Medium'; }
}
