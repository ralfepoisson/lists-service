/** A live provider-owned section of one tenant-visible task list. */
export interface TaskListSection {
  readonly id: string;
  readonly listId: string;
  readonly name: string;
}
