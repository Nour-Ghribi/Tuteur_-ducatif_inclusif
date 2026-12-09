"""Courses of a class and their documents: the corpus the tutor retrieves from."""

from .retrieval import CourseRetrievalAdapter, retrieval_scope
from .service import CourseService

__all__ = ["CourseRetrievalAdapter", "CourseService", "retrieval_scope"]
