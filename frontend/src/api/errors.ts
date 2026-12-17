export class ApiError extends Error {
  readonly status: number;
  readonly error: string;
  readonly details?: unknown;

  constructor(status: number, error: string, details?: unknown) {
    super(error);
    this.name = "ApiError";
    this.status = status;
    this.error = error;
    this.details = details;
  }
}
