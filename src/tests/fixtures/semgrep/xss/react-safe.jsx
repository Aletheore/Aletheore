function Greeting({ req }) {
  const name = req.query.name;
  return <div dangerouslySetInnerHTML={{__html: marked(name, {sanitize: true})}} />;
}
