fn f(user: User, doc: Doc) -> Result<(), E> {
    if !user.is_admin { return Err(E::Forbidden); }  // effect: role is_admin
    if doc.is_empty { return Err(E::Empty); }  // not an effect
    Ok(())
}
