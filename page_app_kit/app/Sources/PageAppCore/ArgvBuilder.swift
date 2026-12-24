/// The argv a backend action runs with: the template with `{python}` replaced by the baked
/// interpreter and `{request}` by this run's request file, each as one whole element.
///
/// Nothing is joined, quoted, or split: the live layer hands the array to `posix_spawn`
/// directly, never to a shell, so a path holding spaces or shell metacharacters stays one
/// argument and means only itself. ``ActionSpec`` refuses a template where a placeholder is
/// not a whole element, so no element is ever partly substituted.
public func buildArgv(_ spec: ActionSpec, python: String, requestPath: String) -> [String] {
  spec.command.map { element in
    switch element {
    case ActionSpec.pythonToken: python
    case ActionSpec.requestToken: requestPath
    default: element
    }
  }
}

/// The argv a portable Homebrew backend action runs with: `{python}` resolves to
/// `runtime.pythonPath`, `./...` script arguments resolve inside `runtime.scriptRoot`, and
/// `{request}` is substituted untouched.
public func buildArgv(
  _ spec: ActionSpec, runtime: ResolvedHomebrewRuntime, requestPath: String
) -> Result<[String], HomebrewRuntimeError> {
  var result: [String] = []
  result.reserveCapacity(spec.command.count)
  for element in spec.command {
    switch element {
    case ActionSpec.pythonToken:
      result.append(runtime.pythonPath)
    case ActionSpec.requestToken:
      result.append(requestPath)
    default:
      switch HomebrewRuntime.resolveScriptArgument(element, scriptRoot: runtime.scriptRoot) {
      case .success(let resolved):
        result.append(resolved)
      case .failure(let error):
        return .failure(error)
      }
    }
  }
  return .success(result)
}
