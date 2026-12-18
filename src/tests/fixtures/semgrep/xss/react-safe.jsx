function Greeting({ req }) {
  const name = req.query.name;
  return <div>{name}</div>;
}
